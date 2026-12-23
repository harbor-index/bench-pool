"""Backend `local`: batch files an agent on this machine answers, then `ingest`.

export  writes `<work>/<task>/batch-NNN.json`, each self-contained:
        {"task", "prompt_version", "instructions", "how_to_answer", "output_schema", "items": [...]}
        items: {"id", "name", "text", "input", "read"} (screen items also carry "origin").
        A benchmark with nothing to read is stored as `unreadable` at once, without a batch.
        Ids already waiting in an unanswered batch are not exported again.
ingest  reads every `batch-NNN.out.json` = {"model": "...", "results": [row, ...]}, validates each
        row against the text in the batch file (the quote check), stamps and merges the good ones,
        and moves both files to `<work>/<task>/done/`. Rejected items stay due.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from bp import common
from bp.judge import packets, queue, schema, scores, store
from bp.judge.runner import Counter, refresh, screen_text

WORK = common.WORK / "judge"
BATCH_CHARS = 350_000      # text of the items; the prompt and JSON escaping add the rest
DEFAULT_BATCH = {"screen": 20, "profile": 8}

HOW_TO_ANSWER = """You are the judge for this batch. Read `instructions` and follow them exactly. For every entry of `items`, read its `text` (that is everything there is to read; do not look anything up) and write one answer object in the shape of `output_schema.example`, with `id` copied from the item. Copy every quote character for character from the item's `text`: a program checks each quote against that text and throws away facts whose quote it cannot find.

Write the answers to the file named in `answer_file` (same folder as this file), as JSON:
{"model": "<the name of the model you are>", "results": [<one object per item, in any order>]}
Write nothing else to that file."""


def task_dir(work: Path, task: str) -> Path:
    return Path(work) / task


def batch_files(work: Path, task: str) -> list[Path]:
    return sorted(p for p in task_dir(work, task).glob("batch-*.json") if not p.name.endswith(".out.json"))


def pending_ids(work: Path, task: str) -> set[str]:
    out: set[str] = set()
    for path in batch_files(work, task):
        try:
            out |= {str(i.get("id")) for i in common.read_json(path)["items"]}
        except (ValueError, KeyError, TypeError):
            continue
    return out


def next_number(work: Path, task: str) -> int:
    nums = [int(m.group(1)) for p in list(task_dir(work, task).glob("batch-*.json")) + list((task_dir(work, task) / "done").glob("batch-*.json"))
            if (m := re.match(r"batch-(\d+)", p.name))]
    return max(nums, default=0) + 1


def output_schema(task: str) -> dict:
    return {"example": schema.EXAMPLES[task], "enums": schema.ENUMS[task],
            "limits": {"characters": {k: v for k, v in schema.LIMITS.items()
                                      if (task == "screen") == (k in ("why", "name"))}}}


def _write_batches(task: str, work: Path, items: list[dict], size: int) -> list[Path]:
    version, text = queue.prompt(task)
    batches: list[list[dict]] = []
    chars = 0
    for item in items:
        if not batches or len(batches[-1]) >= size or (batches[-1] and chars + len(item["text"]) > BATCH_CHARS):
            batches.append([])
            chars = 0
        batches[-1].append(item)
        chars += len(item["text"])
    out = []
    number = next_number(work, task)
    for chunk in batches:
        path = task_dir(work, task) / f"batch-{number:03d}.json"
        common.write_json(path, {"task": task, "prompt_version": version, "answer_file": path.name.replace(".json", ".out.json"),
                                 "instructions": text, "how_to_answer": HOW_TO_ANSWER,
                                 "output_schema": output_schema(task), "items": chunk})
        out.append(path)
        number += 1
    return out


def export(task: str, state_dir: Path, work: Path, cache: packets.Cache, candidates: Path,
           limit: int | None, size: int | None, ids: list[str], force: bool) -> tuple[Counter, int]:
    counts = Counter()
    size = size or DEFAULT_BATCH[task]
    waiting = pending_ids(work, task)
    version, _ = queue.prompt(task)
    items: list[dict] = []
    if task == "screen":
        due = [c for c in queue.screen_due(candidates, state_dir, ids, force) if c["rid"] not in waiting][: limit or None]
        for cand in due:
            text = screen_text(cand)
            items.append({"id": cand["rid"], "name": cand.get("title") or "", "text": text, "input": common.digest(text),
                          "origin": cand.get("origin") or ""})
    else:
        refresh(state_dir, cache)
        pending = [(b, r) for b, r in queue.profile_due(state_dir, cache, version, ids, force) if b["id"] not in waiting]
        due = queue.select_profiles(pending, limit, ids)
        existing = common.by_id(common.read_jsonl(state_dir / "profiles.jsonl"))
        names = {b["id"]: b["name"] for b in common.read_jsonl(state_dir / "benchmarks.jsonl")}
        for bench, why_due in due:
            try:
                packet = packets.build(bench, cache)
            except Exception as err:  # noqa: BLE001 - one benchmark's sources must not stop the stage
                counts.add("failed")
                common.warn(f"profile {bench['id']}: could not build what to read: {err!r}"[:300])
                continue
            for note in packet["notes"]:
                common.say(f"profile {bench['id']}: {note}")
            chars = packet["chars"]
            common.say(f"profile {bench['id']} {packet['name']}: {why_due}; read paper {packet['read']['paper_chars']}, "
                       f"readme {packet['read']['readme_chars']}, total {chars['total']} characters"
                       + (f"; {'; '.join(packet['read']['cut'])}" if packet["read"].get("cut") else ""))
            old = existing.get(bench["id"])
            lost = store.lost_source(old, packet["read"])
            if lost or not packets.has_material(packet):
                counts.add("unreadable")
                row = packets.unreadable_row(packet, "local", version)
                row["source_urls"] = packets.source_urls(bench)
                store.merge("profile", state_dir, [row])
                common.say(f"profile {bench['id']}: missing {lost or 'source material'}")
                continue
            item = {k: packet[k] for k in ("id", "name", "text", "input", "read", "sections")}
            if bench.get("parent"):
                item["family"] = names.get(bench["parent"])
            if old and old["include"] == "yes":
                item["previous"] = scores.comparison(bench, old)
            if why_due == "evidence":
                item["follow_up"] = True
            items.append(item)
    counts.add("attempted", len(items))
    for path in _write_batches(task, work, items, size):
        data = common.read_json(path)
        common.say(f"wrote {path} ({len(data['items'])} items, {path.stat().st_size} bytes)")
    counts["exported"] = len(items)
    return counts, (1 if counts["failed"] and not items and not counts["unreadable"] else 0)


def ingest(task: str, state_dir: Path, work: Path) -> tuple[Counter, int]:
    counts = Counter()
    done_dir = task_dir(work, task) / "done"
    if task == "profile":
        existing = common.by_id(common.read_jsonl(state_dir / "profiles.jsonl"))
        benchmarks = common.by_id(common.read_jsonl(state_dir / "benchmarks.jsonl"))
    version_now, _ = queue.prompt(task)
    for path in batch_files(work, task):
        out_path = path.with_name(path.name.replace(".json", ".out.json"))
        if not out_path.exists():
            common.say(f"{path.name}: no answers yet ({out_path.name} is missing)")
            continue
        batch = common.read_json(path)
        try:
            answer = common.read_json(out_path)
            results = answer["results"] if isinstance(answer, dict) else answer
            model = (answer.get("model") if isinstance(answer, dict) else None) or "unknown"
            if not isinstance(results, list):
                raise ValueError("results is not a list")
        except (ValueError, KeyError, TypeError) as err:
            common.warn(f"{out_path.name}: cannot be read ({err}); left in place")
            counts.add("failed", len(batch["items"]))
            continue
        version = batch.get("prompt_version") or version_now
        got = {str(r.get("id")): r for r in results if isinstance(r, dict)}
        rows, tally, reasons = [], {"valid": 0, "fixed": 0, "rejected": 0}, []
        for item in batch["items"]:
            counts.add("attempted")
            row = got.get(item["id"])
            if row is None:
                clean, problems = None, ["no answer for this id"]
            elif task == "screen":
                clean, problems = schema.validate_screen(row, {"rid": item["id"], "origin": item.get("origin"), "title": item.get("name")})
            else:
                clean, problems = schema.validate_profile(row, item["text"], item["id"])
            if clean is None:
                tally["rejected"] += 1
                counts.add("rejected")
                reasons.append(f"  {item['id']} rejected: {'; '.join(problems)}")
                continue
            tally["fixed" if problems else "valid"] += 1
            counts.add("fixed" if problems else "ok")
            if problems:
                reasons.append(f"  {item['id']} fixed: {'; '.join(problems)}")
            stamped = store.stamp(task, clean, "local", model, version, item)
            if item.get("follow_up"):
                stamped["evidence_checked"] = item["input"]
            if task == "profile" and item["id"] in existing:
                bench, old = benchmarks.get(item["id"]), existing.get(item["id"])
                if bench and old.get("include") == "yes":
                    same = item.get("previous") == scores.comparison(bench, old) and row.get("same_evaluation")
                    scores.carry_context(bench, old, stamped, same)
            rows.append(stamped)
        merged = store.merge(task, state_dir, rows)
        done_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), done_dir / path.name)
        shutil.move(str(out_path), done_dir / out_path.name)
        common.say(f"{path.name} ({model}): {tally['valid']} valid, {tally['fixed']} fixed, {tally['rejected']} rejected"
                   + (f"; {merged['kept_old']} kept the earlier good answer" if merged["kept_old"] else ""))
        for line in reasons:
            common.say(line)
        if version != version_now:
            common.say(f"  note: answered with prompt {version}, the current prompt is {version_now}; these stay due")
    return counts, (1 if counts["attempted"] and not (counts["ok"] + counts["fixed"]) else 0)
