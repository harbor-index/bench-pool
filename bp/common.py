"""Shared by every stage: where files live, how they are read and written, how the web is fetched.

Standard library only. Every stage imports from here and from nothing else in `bp`
except where docs/design.md says so, so stages can be built and tested alone.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from bp.taxonomy import AREAS

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"            # downloads; git-ignored, kept between CI runs by the Actions cache
WORK = DATA / "work"          # derived, large, rebuilt every run; git-ignored
STATE = DATA / "state"        # what the pipeline has learned; committed, sorted, one record a line
SOURCES = DATA / "sources"    # our own connectors' day files; committed
WEB_DATA = ROOT / "web" / "data" / "v2"   # what the site reads

UA = "bench-pool/2 (benchmark discovery; https://github.com/harbor-index/bench-pool)"

MODES = ("agentic", "modified", "non")


def today() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def daily_deadline_reached() -> bool:
    return time.time() >= float(os.getenv("BP_PROFILE_DEADLINE") or "inf")


def say(*parts) -> None:
    print(*parts, flush=True)


def warn(*parts) -> None:
    print(*parts, file=sys.stderr, flush=True)


def load_env(path: Path = ROOT / ".env") -> None:
    """Read KEY=value lines from .env into the environment, without replacing what is already set."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# ------------------------------------------------------------------ files

def _atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)      # mkstemp makes the file private; the site and git need it readable
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path: Path, obj, indent: int | None = 1) -> None:
    _atomic(path, json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=False) + "\n")


STATE_PART_BYTES = 48 * 1024 * 1024


def _part(path, index):
    return path if not index else path.with_name(f"{path.name}.part-{index:04d}")


def jsonl_parts(path: Path) -> list[Path]:
    """Finish a complete staged set if a runner stopped during replacement."""
    pending = path.with_name(path.name + ".pending")
    manifest = pending / "parts"
    if not manifest.exists():
        return [path, *sorted(path.parent.glob(path.name + ".part-*"))] if path.exists() else []
    parts = [_part(path, i) for i in range(read_json(manifest))]
    for dest in parts:
        source = pending / dest.name
        if source.exists():
            source.replace(dest)
    for old in set(path.parent.glob(path.name + ".part-*")).difference(parts):
        old.unlink()
    manifest.unlink()
    pending.rmdir()
    return parts


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for part in jsonl_parts(path):
        with part.open(encoding="utf-8") as stream:
            rows.extend(json.loads(line) for line in stream if line.strip())
    return rows


def write_jsonl(path: Path, rows: list[dict], key: str = "id") -> None:
    """One record a line, sorted by `key`, so a daily commit is a small readable diff."""
    previous = jsonl_parts(path)
    pending = path.with_name(path.name + ".pending")
    if pending.exists():  # Interrupted before the complete set was marked ready.
        shutil.rmtree(pending)
    lines, size, index = [], 0, 0
    for row in sorted(rows, key=lambda r: str(r.get(key, ""))):
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        length = len(line.encode())
        if size and size + length > STATE_PART_BYTES and path.parent.name == "state":
            _atomic(pending / _part(path, index).name, "".join(lines))
            index += 1
            lines, size = [], 0
        lines.append(line)
        size += length
    if not index and len(previous) <= 1:
        return _atomic(path, "".join(lines))
    _atomic(pending / _part(path, index).name, "".join(lines))
    write_json(pending / "parts", index + 1)
    jsonl_parts(path)


def by_id(rows: list[dict], key: str = "id") -> dict[str, dict]:
    return {r[key]: r for r in rows}


def has_profile_source(row: dict | None) -> bool:
    read = (row or {}).get("read") or {}
    return bool(read.get("paper") or read.get("readme") or read.get("pages"))


def apply_relationships(benchmarks, profiles):
    """A documented split overrides a proposed family link only for that exact pair."""
    by_id = {b["id"]: b for b in benchmarks}
    for b in benchmarks:
        parent = by_id.get(b.get("parent"))
        p = profiles.get(b["id"], {})
        if (parent and p.get("relationship") == "unrelated" and p.get("identity_note")
                and p.get("evidence", {}).get("identity") and p.get("proposed_parent") == parent["id"]):
            b.update(proposed_parent=parent["id"], parent=None, relation=None)


def needs_sources(row: dict) -> bool:
    return row.get("include") == "unreadable" or (row.get("include") == "yes" and not has_profile_source(row))


def keep_good(old: dict | None, new: dict, ok) -> dict:
    """A failed or empty re-check never replaces an earlier good answer.

    `ok(row)` says whether a row carries a usable answer. When the new row does not
    and the old one does, the old row is kept and only stamped with the failed attempt.
    """
    if old and ok(old) and not ok(new):
        kept = dict(old)
        kept["last_attempt"] = {"at": now(), "note": str(new.get("note") or new.get("error") or new.get("status") or "no answer")[:200]}
        return kept
    return new


def digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ names

def name_parts(text: str) -> str:
    """Keep meaningful punctuation when forming benchmark keys."""
    text = re.sub(r"(?<=\w)\*(?=\w)", " star ", text)
    return re.sub(r"(?<=\d)\.(?=\d)", " dot ", text.replace("+", " plus "))


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name_parts(text or "").lower())


# ------------------------------------------------------------------ web

class FetchError(Exception):
    def __init__(self, url: str, status: int | None, note: str):
        super().__init__(f"{status or 'error'} {url}: {note}")
        self.url, self.status, self.note = url, status, note


def http_body(raw: bytes, limit: int = 64 * 1024 * 1024) -> bytes:
    """Some feeds return gzip even for identity requests. Bound the expanded body."""
    if not raw.startswith(b"\x1f\x8b"):
        return raw
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            body = stream.read(limit + 1)
    except (EOFError, zlib.error) as err:
        raise OSError("invalid gzip response") from err
    if len(body) > limit:
        raise OSError("oversized gzip response")
    return body


def fetch(url: str, headers: dict | None = None, timeout: int = 60, tries: int = 3, data: bytes | None = None,
          response_headers: dict | None = None) -> bytes:
    """GET (or POST when `data` is given) with retries on 429 and 5xx. Raises FetchError."""
    head = {"User-Agent": UA, **(headers or {})}
    url = urllib.parse.quote(url, safe="%/:=&?~#+!$,;'@()*[]")     # a path with non-ASCII letters (a Chinese file name)
    last = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=head, data=data), timeout=timeout) as resp:
                if response_headers is not None:
                    response_headers.update({k.lower(): v for k, v in resp.headers.items()})
                return http_body(resp.read())
        except urllib.error.HTTPError as err:
            last = FetchError(url, err.code, err.reason or "")
            if err.code not in (429, 500, 502, 503, 504) or attempt + 1 == tries:
                raise last from None
            delay = (err.headers.get("Retry-After") or "").strip()
            wait = int(delay) if delay.isdecimal() else 5 * (attempt + 1) ** 2
        except (OSError, http.client.HTTPException) as err:   # includes a body cut off mid-download
            last = FetchError(url, None, (str(err) or type(err).__name__)[:120])
            wait = 5 * (attempt + 1)
        if attempt < tries - 1:
            time.sleep(min(wait, 90))
    raise last


def fetch_text(url: str, **kw) -> str:
    return fetch(url, **kw).decode("utf-8", "replace")


def fetch_json(url: str, **kw):
    return json.loads(fetch(url, **kw))


def github_headers() -> dict:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    return {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}


def cached(path: Path, url: str, max_age_days: float | None = None, **kw) -> bytes:
    """Download to `path` unless a fresh enough copy is there. `None` means never refetch."""
    if path.exists() and path.stat().st_size > 0:
        age = (time.time() - path.stat().st_mtime) / 86400
        if max_age_days is None or age < max_age_days:
            return path.read_bytes()
    body = fetch(url, **kw)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return body
