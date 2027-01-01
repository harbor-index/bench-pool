"""Backend `api`: an OpenAI-compatible chat-completions endpoint, configured in `.env`.

    OPENAI_BASE_URL=https://.../v1
    OPENAI_API_KEY=...
    OPENAI_MODEL=...
    OPENAI_REASONING_EFFORT=high  # optional: require this effort from the endpoint
    OPENAI_MAX_TOKENS=24000        # optional: room for the reply, for models that reason at length
    OPENAI_THINKING=off            # optional: ask such a model to skip its long reasoning

Callers that manage retries pass an empty wait list. A rejected key or exhausted
quota raises `Refused` immediately so the stage can stop.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from bp import common

RETRY_WAITS = (15, 45, 120, 300, 300)      # seconds; an overloaded endpoint is waited out, not skipped
RETRY_HTTP = (408, 429, 500, 502, 503, 504, 529)
_usage_lock = threading.Lock()
QUOTA_WORDS = re.compile(r"quota|credit|balance|billing|insufficient|payment|exceeded your|out of funds|recharge", re.I)


class Unavailable(Exception):
    """The endpoint will not answer anything now (no credit, key rejected, not configured)."""


class Refused(Unavailable):
    pass


class CallError(Exception):
    """This one call failed; others may still work."""

    def __init__(self, message, *, retryable=True):
        super().__init__(message)
        self.retryable = retryable


def configured() -> tuple[str, str, str] | None:
    common.load_env()
    base, key, model = (os.environ.get(k, "").strip() for k in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL"))
    if not (base and key and model):
        return None
    base = base.rstrip("/")
    if not urlparse(base).path.strip("/"):
        base += "/v1"
    return base, key, model


def model_name() -> str | None:
    conf = configured()
    return conf[2] if conf else None


def refusal(code: int, detail: str) -> bool:
    """Does this HTTP error mean "no more calls will be answered" (as opposed to "try later")?"""
    if code in (401, 402):
        return True
    if code == 403:
        return True if QUOTA_WORDS.search(detail) or "key" in detail.lower() else False
    if code == 429:
        return bool(re.search(r"insufficient_quota|insufficient user quota|no credit|credit balance|billing", detail, re.I))
    return False


def record_usage(path, data, model, **details):
    """Log counters and request metadata without the prompt or reply."""
    usage = data.get("usage") or {}
    row = {
        "at": common.now(), "model": data.get("model") or model,
        "input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens"),
        "cached": usage.get("prompt_cache_hit_tokens", (usage.get("prompt_tokens_details") or {}).get("cached_tokens")),
        "reasoning": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        **details,
    }
    with _usage_lock, open(path, "a", encoding="utf-8") as file:
        file.write(json.dumps(row) + "\n")


def complete(system: str, user: str | list, timeout: int = 900, waits=None, *, max_tokens=None, details=None) -> str:
    """Return the reply text and populate optional per-attempt diagnostics."""
    conf = configured()
    if not conf:
        raise Unavailable("OPENAI_BASE_URL, OPENAI_API_KEY and OPENAI_MODEL must all be set (in .env or the environment)")
    base, key, model = conf
    effort = os.environ.get("OPENAI_REASONING_EFFORT", "").strip()
    body = {"model": model, "reasoning_effort": effort or "low",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if os.environ.get("OPENAI_THINKING", "").strip().lower() in ("off", "false", "0", "no"):
        if effort:
            raise Unavailable("Choose either OPENAI_REASONING_EFFORT or OPENAI_THINKING=off")
        body.pop("reasoning_effort")
        body["thinking"] = {"type": "disabled"}
    configured_limit = os.environ.get("OPENAI_MAX_TOKENS", "").strip()
    limit_key = "max_completion_tokens" if effort else "max_tokens"
    if configured_limit.isdigit():
        body[limit_key] = int(configured_limit)
    waits = list(RETRY_WAITS if waits is None else waits)
    while True:
        payload = {**body, limit_key: max_tokens} if max_tokens else body
        req = urllib.request.Request(base + "/chat/completions", data=json.dumps(payload).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                              "User-Agent": common.UA})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read())
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "replace")[:300]
            if not effort and err.code == 400 and "reasoning" in detail.lower() and "reasoning_effort" in body:
                body.pop("reasoning_effort")            # this model takes no effort setting
                continue
            if max_tokens and err.code in (400, 422) and "max_tokens" in detail.lower():
                max_tokens = None
                continue
            refused = refusal(err.code, detail)
            unavailable = "model_not_found" in detail or "no available channel" in detail
            if not refused and not unavailable and err.code in RETRY_HTTP and waits:
                time.sleep(waits.pop(0))
                continue
            if details is not None:
                details["http_status"] = err.code
            if refused:
                raise Refused(f"the endpoint refused the call ({err.code}): {detail}") from None
            if unavailable:
                raise Unavailable(f"the endpoint has no model named {model!r} for this key: {detail}") from None
            raise CallError(f"HTTP {err.code}", retryable=err.code in RETRY_HTTP) from None
        except (urllib.error.URLError, http.client.HTTPException, OSError) as err:     # includes timeouts, resets, SSL errors
            if waits:
                time.sleep(waits.pop(0))
                continue
            if details is not None:
                cause = getattr(err, "reason", None)
                details["network_error"] = type(cause if isinstance(cause, Exception) else err).__name__
            raise CallError(f"endpoint not reachable: {err}") from None
        except ValueError as err:
            raise CallError(f"the endpoint's answer is not JSON: {err}") from None
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise CallError("the endpoint's answer has no message") from None
        if details is None:
            details = {}
        details["finish_reason"] = choice.get("finish_reason")
        details["effort"] = payload.get("reasoning_effort")
        details["content_chars"] = len(content) if isinstance(content, str) else 0
        details["max_tokens"] = payload.get(limit_key)
        if path := os.environ.get("BP_USAGE_FILE"):
            record_usage(path, data, model, **details)
        usage = data.get("usage") or {}
        details.update(model=data.get("model") or model,
                       input=usage.get("prompt_tokens"), output=usage.get("completion_tokens"))
        return content
