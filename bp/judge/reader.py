"""Bounded model calls and progress for a single review stage."""

import threading
import time

from bp import common
from bp.judge import api, records, store


class Reader:
    def __init__(self, stage, system, *, state=None, backfill=False, deadline=float("inf"), waits=None):
        self.stage = stage
        self.state = state
        self.system = system
        self.deadline = deadline
        waits = (10, 30) if waits is None else waits
        self.waits = waits[:1] if backfill else waits
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.tokens_in = self.tokens_out = self.missing_usage = 0
        self.deferred = [] if backfill else None
        self.retrying = False
        self.resume = {}

    def passes(self, items):
        """Backfill reserves the last attempt for missing items after the first pass."""
        yield items
        if self.deferred and not self.stopped.is_set() and time.time() < self.deadline:
            pending, self.deferred = self.deferred, None
            self.retrying = True
            self.waits = ()
            common.say(f"{self.stage}: retrying {len(pending)} incomplete requests")
            yield pending

    def defer(self, item, error=None):
        if self.deferred is None or (isinstance(error, api.CallError) and not error.retryable):
            return False
        with self.lock:
            self.deferred.append(item)
        return True

    def progress(self, done, total):
        elapsed = time.monotonic() - self.started
        common.say(f"{self.stage}: {done}/{total} completed, {total - done} remaining, "
                   f"{elapsed:.0f}s elapsed, tokens in={self.tokens_in} out={self.tokens_out}, "
                   f"{self.missing_usage} responses without usage")

    def ask(self, label, message, parse, *, retry=True, system=None, stage=None, **tags):
        system = system or self.system
        start, budget = self.resume.pop(label, (1, None))
        for attempt, delay in enumerate((*self.waits, None) if retry else (None,), start):
            if self.stopped.is_set() or time.time() >= self.deadline:
                raise api.CallError("review stopped or deadline reached", retryable=False)
            started = time.monotonic()
            details = dict(tags, attempt=attempt, catch_up=self.retrying)
            reply, error = None, None
            try:
                reply = api.complete(system, message, timeout=240, waits=[], max_tokens=budget, details=details)
                with self.lock:
                    self.tokens_in += details.get("input") or 0
                    self.tokens_out += details.get("output") or 0
                    self.missing_usage += details.get("input") is None or details.get("output") is None
                if details.get("finish_reason") == "length":
                    base = details.get("max_tokens") or details.get("output")
                    if not budget and base:
                        budget = 2 * base
                    raise ValueError("truncated reply")
                if not isinstance(reply, str) or not reply.strip():
                    raise ValueError("empty or non-text reply")
                return parse(reply)
            except api.Unavailable as err:
                self.stopped.set()
                status = details.get("http_status")
                reason = "access or quota refused" if isinstance(err, api.Refused) else "model unavailable"
                error = reason
                common.warn(f"{label}: {reason}" + (f" (HTTP {status})" if status else ""))
                raise
            except (api.CallError, ValueError) as err:
                reason = details.get("network_error") or str(err)
                error = reason
                note = f"attempt {attempt} after {time.monotonic() - started:.1f}s: {reason}"
                if details.get("finish_reason"):
                    note += f" (finish_reason={details['finish_reason']})"
                retryable = not isinstance(err, api.CallError) or err.retryable
                if not retryable or delay is None or time.time() + delay >= self.deadline:
                    if retryable and self.deferred is not None:
                        self.resume[label] = (attempt + 1, budget)
                    if isinstance(err, ValueError):
                        raise ValueError(note) from None
                    raise api.CallError(note, retryable=retryable) from None
                common.warn(f"{label} {note}, retrying in {delay}s")
            finally:
                if self.state is not None:
                    request = message if isinstance(message, str) else [
                        part for part in message if part["type"] == "text"]
                    records.record(self.state, stage or self.stage, label=label, system=system, request=request,
                                   answer=store.answer_text(reply), error=error, **details)
            time.sleep(delay)
