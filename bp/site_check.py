"""Reject mixed or inconsistent snapshots before a Pages upload."""

from __future__ import annotations

import base64
import collections
import hashlib
import json
from pathlib import Path

from bp import common, export, priority
from bp.collect import announcements
from bp.judge.release import review_rows


def validate(out: Path, state: Path) -> dict:
    meta = common.read_json(out / "meta.json")
    day = priority.as_date(meta["today"])
    if not day:
        raise ValueError("Invalid snapshot date")
    files = {}
    evidence = [name for name in export.EVIDENCE_FILES if name in meta["files"]]
    for name in (*export.FILES, *evidence):
        raw = (out / name).read_bytes()
        digest = "sha256-" + base64.b64encode(hashlib.sha256(raw).digest()).decode()
        if digest != meta["integrity"].get(name) or len(raw) != meta["files"].get(name):
            raise ValueError(f"Snapshot mismatch for {name}")
        files[name] = json.loads(raw)
    if (
        hashlib.sha256(json.dumps(meta["integrity"], sort_keys=True).encode()).hexdigest()[:16]
        != meta["snapshot_id"]
    ):
        raise ValueError("Snapshot identifier mismatch")
    rows = files["candidates.json"]
    states = collections.Counter(b["state"] for b in files["index.json"])
    for key, status in (("included", "candidate"), ("waiting", "not_profiled"),
                        ("unreadable", "unreadable"), ("excluded", "excluded")):
        if meta["funnel"].get(key) != states[status]:
            raise ValueError(f"Index count mismatch for {key}")
    if {b["id"] for b in files["index.json"] if b["state"] == "candidate"} != {c["id"] for c in rows}:
        raise ValueError("Index and candidate IDs disagree")
    priorities = common.by_id(common.read_jsonl(state / "priority.jsonl"))
    if not rows or len(rows) != len(priorities) or {c["id"] for c in rows} != set(priorities):
        raise ValueError("Candidate IDs disagree with priority state")
    totals = collections.Counter(meta["funnel"]["levels"])
    totals[None] = meta["funnel"].get("unrated", 0)
    if collections.Counter(c["level"] for c in rows if not c.get("series_only")) != totals:
        raise ValueError("Priority totals disagree with candidates")
    if sum(1 for c in rows if c.get("series_only")) != meta["funnel"].get("series", 0):
        raise ValueError("Series count disagrees with candidates")
    adapter = files["adapter.json"]
    suggested = adapter["suggested"]
    if [c["id"] for c in suggested] != [
        c["id"] for c in rows if c["can_suggest"] and c["level"] in ("critical", "high")
    ]:
        raise ValueError("Adapter suggestions disagree with candidates")
    editions = {}
    for entry in files["index.json"]:
        if name := entry.get("detail_file"):
            bid = entry["id"]
            review = files[name].get(bid, {}).get("assessment")
            if not review or review["level"] != entry["level"] or review["next_step"] != entry["next_step"]:
                raise ValueError(f"Edition evidence mismatch for {bid}")
            editions[bid] = review
    expected = {bid: row["level"] for bid, row in editions.items()
                if row.get("can_suggest") and row["level"] in ("critical", "high")}
    if {b["id"]: b["level"] for b in adapter.get("edition_suggestions", [])} != expected:
        raise ValueError("Adapter suggestions disagree with edition reviews")
    sources = common.read_jsonl(state / "release_reports.jsonl")
    valid = {
        json.dumps(r, sort_keys=True)
        for r in review_rows(
            announcements.entries(state, common.read_json(state / "model_cards.json", {}).get("benchmarks", [])),
            sources,
            common.read_jsonl(state / "release_readings.jsonl"),
            day,
        )
    }
    count = 0
    for c in rows:
        p = priorities[c["id"]]
        if evidence or "detail_file" in c:
            detail = files.get(c.get("detail_file"), {}).get(c["id"])
            fields = ("score_evidence", "best", "verification", "comparison_results", "recent", "reported")
            if not detail or any(detail.get(k) != p.get(k) for k in fields):
                raise ValueError(f"Candidate evidence mismatch for {c['id']}")
        if c.get("auto_level", c["level"]) != p["level"] or any(
            c.get(k) != p.get(k) for k in ("score_pct", "task_scope")
        ):
            raise ValueError(f"Priority mismatch for {c['id']}")
        if c["can_suggest"] and (
            c["harbor"] != "none" or c["done"] or c["adapter"] or not p.get("adapter_eligible")
        ):
            raise ValueError(f"Ineligible adapter suggestion for {c['id']}")
        for r in c.get("report_readings", []):
            if json.dumps(r, sort_keys=True) not in valid:
                raise ValueError(f"Stale report evidence for {c['id']}")
            count += 1
    if count != meta["report_review"]["readings"] or count + meta["report_review"]["pending"] != len(valid):
        raise ValueError("Report evidence totals disagree with the published snapshot")
    return {
        "snapshot": meta["snapshot_id"],
        "files": len(files),
        "candidates": len(rows),
        "readings": count,
        "suggestions": len(suggested),
        "edition_suggestions": len(expected),
    }


if __name__ == "__main__":
    print(json.dumps(validate(common.WEB_DATA, common.STATE)))
