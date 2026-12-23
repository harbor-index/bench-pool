"""Inspect the incremental review queue without downloading sources or running a model."""

import argparse
from collections import Counter
import json
from pathlib import Path

from bp import common, priority
from bp.judge import packets, queue, release, scores


def report_queue(st):
    entries = st.get("report_entries", st["model_cards"].get("benchmarks", []))
    readings = common.by_id(st["release_readings"])
    return [r for r, _, _ in release.due_reports(st["release_reports"], entries, readings)]


def score_queue(st, mentions, today):
    batches = scores.pending_batches(st, mentions, today)
    tasks = {}
    for target, batch in batches:
        task = tasks.setdefault(target["id"], {"name": target["name"], "rows": 0, "batches": 0})
        task["rows"] += len(batch)
        task["batches"] += 1
    return {"queued": sum(t["rows"] for t in tasks.values()), "batches": len(batches),
            "benchmarks": len(tasks), "items": tasks}


def plan(state, cache, profile_limit=0):
    today = common.today()
    st = priority.load(state)
    mentions = priority.mentions(st, today)
    work = score_queue(st, mentions, today)
    work["reused"] = sum(len(rows.keys() & st["score_reviews"].keys()) for _, rows in scores.groups(st, mentions))
    due = queue.profile_due(state, cache, queue.prompt("profile")[0], today=today)
    selected = queue.select_profiles(due, profile_limit)
    papers = report_queue(st)
    refresh = queue.refresh_plan(state, cache)
    selected_sources = queue.select_refresh(refresh, queue.REFRESH_LIMIT)
    present = sum(bool(when) for _, _, _, when in refresh)
    return {
        "sources": {"due": len(refresh), "missing_local_copy": len(refresh) - present,
                    "repository_changes": sum(changed for _, changed, _, _ in refresh),
                    "selected": len(selected_sources),
                    "items": [{"id": b["id"], "name": b["name"], "pushed": changed}
                              for b, changed, _, _ in selected_sources]},
        "profiles": {"due": len(due), "selected": len(selected), "reasons": Counter(reason for _, reason in due),
                     "items": [{"id": b["id"], "name": b["name"], "reason": reason} for b, reason in due]},
        "reports": {"queued": len(papers), "items": [{"id": r["id"], **r["card"]} for r in papers]},
        "scores": work,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--cache-dir", type=Path, default=packets.CACHE)
    parser.add_argument("--profile-limit", type=int, default=0, help="profile budget, 0 uses the daily schedule")
    parser.add_argument("--json", action="store_true", help="include the complete work list")
    args = parser.parse_args(argv)
    result = plan(args.state_dir, packets.Cache(args.cache_dir, offline=True), args.profile_limit)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for stage, item in result.items():
            print(stage, json.dumps({k: v for k, v in item.items() if k != "items"}))
