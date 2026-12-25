"""`run` with the api backend: take what is due, ask the endpoint, validate, merge into state."""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common
from bp.judge import api, packets, queue, records, schema, scope, store
from bp.judge.reader import Reader

SCREEN_BATCH = 20


class Counter(dict):
    KEYS = ("attempted", "ok", "fixed", "rejected", "failed", "refused", "unreadable", "not_asked")

    def __init__(self):
        super().__init__({k: 0 for k in self.KEYS})
        self._lock = threading.Lock()

    def add(self, key: str, n: int = 1) -> None:
        with self._lock:
            self[key] = self.get(key, 0) + n


def screen_message(candidates: list[dict]) -> str:
    return ("RECORDS\n\n" + "\n\n".join(queue.screen_text(c) for c in candidates)
            + f"\n\nReply with one JSON array of {len(candidates)} objects, one per record in the order given, and nothing else.")


def profile_input(packet: dict):
    text, sections = packet["text"], packet.get("sections", [])
    docs = records.documents(text, sections)
    sources, values = records.numbered(records.passages(docs))
    content = {"id": packet["id"], "name": packet.get("name"), "family": packet.get("family"),
               "catalogue": text.partition("\n\n## [s")[0],
               "sources": sources}
    return json.dumps(content, ensure_ascii=False), sources, values


def profile_message(packet: dict) -> str:
    return profile_input(packet)[0]


def refresh(state_dir: Path, cache: packets.Cache, limit: int = queue.REFRESH_LIMIT, only=None) -> dict:
    """Re-read READMEs and pages older than their refetch age, so a changed source makes its benchmark due."""
    done = queue.refresh(state_dir, cache, limit, only)
    if done["stale"]:
        common.say(f"profile: {done['stale']} profiled benchmarks had sources to read again; re-read {done['refreshed']}")
    return done


def _exit(counts: Counter, stopped: bool) -> int:
    if stopped:
        return 3
    if counts["attempted"] and not (counts["ok"] + counts["fixed"] + counts["unreadable"]):
        return 1
    return 0


# ------------------------------------------------------------------ screen

def run_screen(state_dir: Path, candidates: Path, limit: int | None, ids: list[str], force: bool,
               workers: int = 2, waits=None, *, restricted=False) -> tuple[Counter, int]:
    version, system = queue.prompt("screen")
    due = queue.screen_due(candidates, state_dir, ids, force, restricted=restricted)[: limit or None]
    counts, stop, model = Counter(), threading.Event(), api.model_name()
    reason: list[str] = []
    chunks = [due[i:i + SCREEN_BATCH] for i in range(0, len(due), SCREEN_BATCH)]

    def one(chunk: list[dict]) -> None:
        if stop.is_set():
            counts.add("not_asked", len(chunk))
            return
        counts.add("attempted", len(chunk))
        message = screen_message(chunk)
        request_id = records.request_id(system, message)
        try:
            reply = api.complete(system, message, waits=waits)
            records.record(state_dir, "screen", request_id=request_id, model=model, system=system, request=message,
                           answer=store.answer_text(reply))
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
                records.record(state_dir, "screen-checks", request_id=request_id, candidate=cand["rid"],
                               problems=["missing answer"], validated=None)
                common.say(f"screen {cand['rid']}: rejected: no answer for this id")
                continue
            clean, problems = schema.validate_screen(answer, cand)
            records.record(state_dir, "screen-checks", request_id=request_id, candidate=cand["rid"],
                           problems=problems, validated=clean)
            if clean is None:
                counts.add("rejected")
                common.say(f"screen {cand['rid']}: rejected: {'; '.join(problems)}")
                continue
            counts.add("fixed" if problems else "ok")
            rows.append(store.stamp("screen", clean, "api", model, version,
                                    {"input": common.digest(queue.screen_text(cand))}))
            common.say(f"screen {cand['rid']}: {'benchmark ' + clean['name'] if clean['bench'] else 'not a benchmark'}"
                       + (f" (fixed: {'; '.join(problems)})" if problems else ""))
        store.merge("screen", state_dir, rows)

    with ThreadPoolExecutor(max(1, workers)) as pool:
        list(pool.map(one, chunks))
    if reason:
        common.warn(f"screen: stopped asking: {reason[0]}")
    return counts, _exit(counts, bool(reason))


# ------------------------------------------------------------------ profile

def run_profile(state_dir: Path, cache: packets.Cache, limit: int | None, ids: list[str], force: bool,
                workers: int = 3, waits=None, *, backfill=False, finalize_backfill=False, restricted=False) -> tuple[Counter, int]:
    version, system = queue.prompt("profile")
    deadline = float(os.environ.get("BP_PROFILE_DEADLINE") or "inf")
    counts = Counter()
    if not backfill and time.time() < deadline:
        counts.update(refresh(state_dir, cache, only=set(ids) if restricted else None))
    pending = queue.profile_due(state_dir, cache, version, ids, force, backfill=backfill, restricted=restricted)
    due = queue.select_profiles(pending, limit, ids)
    common.say(f"profile: {len(pending)} due, {len(due)} selected")
    path = state_dir / queue.STATE_FILE["profile"]
    previous = common.by_id(common.read_jsonl(path)) if due else {}
    model = api.model_name()
    names = {b["id"]: b["name"] for b in common.read_jsonl(state_dir / "benchmarks.jsonl")}
    counts.update(queued=len(pending), selected=len(due), waiting=len(pending) - len(due))
    reader = Reader("profile", system, state=state_dir, backfill=backfill, deadline=deadline, waits=waits)
    stop = reader.stopped
    batch = []
    lock = threading.Lock()

    saved = 0

    def checkpoint():
        nonlocal saved
        if batch:
            if finalize_backfill:
                previous.update(common.by_id(batch))
                common.write_jsonl(path, list(previous.values()))
                saved += len(batch)
            else:
                saved += store.merge("profile", state_dir, batch)["written"]
            batch.clear()
            reader.progress(saved, len(due))

    def save(row):
        with lock:
            batch.append(row)
            if len(batch) >= 30:
                checkpoint()

    def one(item: tuple[dict, str]) -> None:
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
        # Rebuild from current sources in the isolated workspace. Daily retains good
        # reviews through a temporary outage of a previously used source.
        lost = None if finalize_backfill else store.lost_source(previous.get(bench["id"]), packet["read"])
        if lost or not packets.has_material(packet):
            counts.add("unreadable")
            status = f"missing {lost}, kept earlier profile" if lost else "nothing to read"
            records.record(state_dir, "profile-checks", benchmark=bench["id"], source_input=packet["input"],
                           read=packet["read"], problems=[status], validated=None)
            save(dict(packets.unreadable_row(packet, "api", version), source_urls=sources))
            common.say(f"profile {bench['id']}: {status} ({why_due})")
            return
        if stop.is_set():
            counts.add("not_asked")
            return
        if time.time() >= deadline:
            counts.add("deferred")
            return
        if not reader.retrying:
            counts.add("attempted")
        bid = bench["id"]
        try:
            packet["family"] = names.get(bench.get("parent") or bench.get("proposed_parent"))
            message, numbered, values = profile_input(packet)
            request_id = records.request_id(system, message)
            answer = reader.ask(f"profile {bid}", message, lambda r: store.parse_json(r, dict),
                                benchmark=bid, source_input=packet["input"], request_id=request_id)
            scope_id = None
            if answer.get("include") == "yes":
                answer, scope_id = scope.review(reader, packet, numbered, values, answer, request_id)
        except api.Unavailable as err:
            counts.add("refused" if isinstance(err, api.Refused) else "failed")
            counts.add("attempted", -1)
            counts.add("not_asked")
            return
        except (api.CallError, ValueError) as err:
            common.warn(f"profile {bid}: {err}")
            if reader.defer(item, err):
                return
            counts.add("failed")
            return
        row, problems = store.profile(state_dir, packet, answer, "api", model, version, system,
                                      request_id=request_id, scope_request_id=scope_id)
        if row is None:
            if reader.defer(item):
                return
            counts.add("rejected")
            common.say(f"profile {bench['id']}: rejected: {'; '.join(problems)}")
            return
        common.say(f"profile {bench['id']} {bench.get('name')}: include {row['include']} ({why_due})"
                   + (f"; fixed: {'; '.join(problems)}" if problems else ""))
        if row["include"] == "unreadable":
            counts.add("unreadable")
            row["source_urls"] = sources
        else:
            counts.add("fixed" if problems else "ok")
        save(row)

    with ThreadPoolExecutor(max(1, workers)) as pool:
        counts["deferred"] = 0
        for items in reader.passes(due):
            list(pool.map(one, items))
            checkpoint()
    if saved < len(due):
        reader.progress(saved, len(due))
    code = _exit(counts, stop.is_set())
    return counts, code
