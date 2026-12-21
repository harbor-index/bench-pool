"""`run` with the api backend: take what is due, ask the endpoint, validate, merge into state.

Shared by both backends: `screen_text` / `profile_text` (what the judge is shown) and
`Counter` (the RESULT counters).
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common
from bp.judge import api, packets, queue, schema, store

SCREEN_BATCH = 20


class Counter(dict):
    KEYS = ("attempted", "ok", "fixed", "rejected", "failed", "refused", "unreadable", "not_asked")

    def __init__(self):
        super().__init__({k: 0 for k in self.KEYS})
        self._lock = threading.Lock()

    def add(self, key: str, n: int = 1) -> None:
        with self._lock:
            self[key] = self.get(key, 0) + n


def screen_text(candidate: dict) -> str:
    rec = store.screen_record(candidate)
    lines = [f"id: {rec['id']}", f"title: {rec['title']}"]
    if rec["source"]:
        lines.append(f"source: {rec['source']}")
    if rec["origin"]:
        lines.append(f"origin: {rec['origin']}")
    if rec["links"]:
        lines.append("links: " + " ; ".join(rec["links"]))
    lines.append("text: " + (rec["text"] or "(none)"))
    return "\n".join(lines)


def screen_message(candidates: list[dict]) -> str:
    return ("RECORDS\n\n" + "\n\n".join(screen_text(c) for c in candidates)
            + f"\n\nReply with one JSON array of {len(candidates)} objects, one per record in the order given, and nothing else.")


def profile_message(packet: dict) -> str:
    return (f"Benchmark id: {packet['id']}\n\nWHAT WAS READ\n\n{packet['text']}\n\n"
            "Reply with the one JSON object for this benchmark, as described, and nothing else.")


def refresh(state_dir: Path, cache: packets.Cache, limit: int = 40) -> None:
    """Re-read READMEs and pages older than their refetch age, so a changed source makes its benchmark due."""
    done = queue.refresh(state_dir, cache, limit)
    if done["stale"]:
        common.say(f"profile: {done['stale']} profiled benchmarks had sources to read again; re-read {done['refreshed']}")


def _exit(counts: Counter, stopped: str | None) -> int:
    if stopped:
        return 3
    if counts["attempted"] and not (counts["ok"] + counts["fixed"] + counts["unreadable"]):
        return 1
    return 0


# ------------------------------------------------------------------ screen

def run_screen(state_dir: Path, candidates: Path, limit: int | None, ids: list[str], force: bool,
               workers: int = 2, waits=None) -> tuple[Counter, int]:
    version, system = queue.prompt("screen")
    due = queue.screen_due(candidates, state_dir, ids, force)[: limit or None]
    counts, stop, model = Counter(), threading.Event(), api.model_name()
    reason: list[str] = []
    chunks = [due[i:i + SCREEN_BATCH] for i in range(0, len(due), SCREEN_BATCH)]

    def one(chunk: list[dict]) -> None:
        if stop.is_set():
            counts.add("not_asked", len(chunk))
            return
        counts.add("attempted", len(chunk))
        try:
            reply = api.complete(system, screen_message(chunk), waits=waits)
            answers = store.parse_json(reply, list)
        except api.Unavailable as err:
            counts.add("refused" if isinstance(err, api.Refused) else "failed")
            counts.add("attempted", -len(chunk))
            counts.add("not_asked", len(chunk))
            reason.append(str(err)[:200])
            stop.set()
            return
        except (api.CallError, ValueError) as err:
            counts.add("failed", len(chunk))
            common.warn(f"screen: a batch of {len(chunk)} failed: {str(err)[:200]}")
            return
        got = {str(a.get("id")): a for a in answers if isinstance(a, dict)}
        rows = []
        for cand in chunk:
            answer = got.get(cand["rid"])
            if answer is None:
                counts.add("rejected")
                common.say(f"screen {cand['rid']}: rejected: no answer for this id")
                continue
            clean, problems = schema.validate_screen(answer, cand)
            if clean is None:
                counts.add("rejected")
                common.say(f"screen {cand['rid']}: rejected: {'; '.join(problems)}")
                continue
            counts.add("fixed" if problems else "ok")
            rows.append(store.stamp("screen", clean, "api", model, version))
            common.say(f"screen {cand['rid']}: {'benchmark ' + clean['name'] if clean['bench'] else 'not a benchmark'}"
                       + (f" (fixed: {'; '.join(problems)})" if problems else ""))
        store.merge("screen", state_dir, rows)

    with ThreadPoolExecutor(max(1, workers)) as pool:
        list(pool.map(one, chunks))
    if reason:
        common.warn(f"screen: stopped asking: {reason[0]}")
    return counts, _exit(counts, reason[0] if reason else None)


# ------------------------------------------------------------------ profile

def run_profile(state_dir: Path, cache: packets.Cache, limit: int | None, ids: list[str], force: bool,
                workers: int = 3, waits=None, *, backfill=False, finalize_backfill=False) -> tuple[Counter, int]:
    version, system = queue.prompt("profile")
    deadline = float(os.environ.get("BP_PROFILE_DEADLINE") or "inf")
    if not backfill and time.time() < deadline:
        refresh(state_dir, cache)
    due = queue.profile_due(state_dir, cache, version, ids, force, backfill=backfill)[: limit or None]
    path = state_dir / queue.STATE_FILE["profile"]
    previous = common.by_id(common.read_jsonl(path)) if due else {}
    counts, stop, model = Counter(), threading.Event(), api.model_name()
    reason: list[str] = []

    batch = []
    lock = threading.Lock()

    def save(row):
        with lock:
            batch.append(row)
            if len(batch) >= 30:
                store.merge("profile", state_dir, batch)
                batch.clear()

    def ask(packet: dict) -> dict | None:
        message = profile_message(packet)
        budget = None
        for attempt in range(1, 4):
            details = {"benchmark": packet["id"], "attempt": attempt}
            reply = api.complete(system, message, timeout=240, max_tokens=budget, details=details,
                                 waits=waits if deadline == float("inf") else [10, 30])
            try:
                return store.parse_json(reply, dict)
            except ValueError:
                finish = details.get("finish_reason")
                used = details.get("output")
                issue = "invalid JSON" if reply.strip() else "empty reply"
                note = f"{issue} (attempt {attempt}, finish_reason={finish}, output={used})"
                if attempt == 3:
                    raise ValueError(note) from None
                if stop.is_set() or time.time() >= deadline:
                    return None
                common.warn(f"profile {packet['id']}: {note}, retrying")
                base = details.get("max_tokens") or used
                if finish == "length" and budget is None and base:
                    budget = 2 * base
                elif budget and details.get("max_tokens") != budget:
                    budget = None

    def one(item: tuple[dict, str]) -> tuple[str, dict | None] | None:
        bench, why_due = item
        if time.time() >= deadline:
            counts.add("deferred")
            return
        if stop.is_set():
            counts.add("not_asked")
            return
        try:
            packet = packets.build(bench, cache)
        except Exception as err:  # noqa: BLE001 - one benchmark's sources must not stop the stage
            counts.add("failed")
            common.warn(f"profile {bench['id']}: could not build what to read: {err!r}"[:300])
            return
        for note in packet["notes"]:
            common.say(f"profile {bench['id']}: {note}")
        sources = packets.source_urls(bench)
        lost = store.lost_source(previous.get(bench["id"]), packet["read"])
        if lost or not packets.has_material(packet):
            counts.add("unreadable")
            save(dict(packets.unreadable_row(packet, "api", version), source_urls=sources))
            status = f"missing {lost}, kept earlier profile" if lost else "nothing to read"
            common.say(f"profile {bench['id']}: {status} ({why_due})")
            return
        if stop.is_set():
            counts.add("not_asked")
            return
        if time.time() >= deadline:
            counts.add("deferred")
            return
        counts.add("attempted")
        try:
            answer = ask(packet)
        except api.Unavailable as err:
            counts.add("refused" if isinstance(err, api.Refused) else "failed")
            counts.add("attempted", -1)
            counts.add("not_asked")
            reason.append(str(err)[:200])
            stop.set()
            return
        except api.CallError as err:
            counts.add("failed")
            common.warn(f"profile {bench['id']}: failed: {str(err)[:200]}")
            return
        except ValueError as err:
            counts.add("failed")
            common.warn(f"profile {bench['id']}: failed: {err}")
            return bench["id"], None
        if answer is None:
            counts.add("deferred")
            return
        clean, problems = schema.validate_profile(answer, packet["text"], bench["id"])
        if clean is None:
            counts.add("rejected")
            common.say(f"profile {bench['id']}: rejected: {'; '.join(problems)}")
            return bench["id"], None
        row = store.stamp("profile", clean, "api", model, version, packet)
        common.say(f"profile {bench['id']} {bench.get('name')}: include {clean['include']} ({why_due})"
                   + (f"; fixed: {'; '.join(problems)}" if problems else ""))
        if row["include"] == "unreadable":
            counts.add("unreadable")
            row["source_urls"] = sources
            if finalize_backfill:
                return bench["id"], row
        else:
            counts.add("fixed" if problems else "ok")
        save(row)

    with ThreadPoolExecutor(max(1, workers)) as pool:
        counts["deferred"] = 0
        pending = dict(result for result in pool.map(one, due) if result)
    if batch:
        store.merge("profile", state_dir, batch)
    if reason:
        common.warn(f"profile: stopped asking: {reason[0]}")
    code = _exit(counts, reason[0] if reason else None)
    answered = counts["ok"] + counts["fixed"] + len(pending)
    if finalize_backfill and pending and answered == len(due):
        # Count completed reviews from earlier runners too, even if the last reply was malformed.
        rows = common.by_id(common.read_jsonl(path))
        if any(queue.reviewed(row, version) for row in rows.values()):
            rows.update(pending)
            common.write_jsonl(path, [row for row in rows.values() if row is not None])
            common.say(f"profile: {counts['unreadable']} unreadable, {len(pending) - counts['unreadable']} left for daily")
            code = 0
    return counts, code
