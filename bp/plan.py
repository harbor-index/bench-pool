"""Inspect the incremental review queue without downloading sources or running a model."""

import argparse
from collections import Counter
import json
from pathlib import Path

from bp import common, priority
from bp.collect import evidence
from bp.judge import packets, queue, release, scores, verify


def report_queue(st):
    entries = st.get("report_entries", st["model_cards"].get("benchmarks", []))
    readings = common.by_id(st["release_readings"])
    return [r for r, _, _ in release.due_reports(st["release_reports"], entries, readings)]


def score_queue(st, mentions, today):
    batches = scores.pending_batches(st, mentions, today)
    tasks = {}
    scheduled = set()
    for target, batch in batches:
        scheduled.update(batch)
        task = tasks.setdefault(target["id"], {"name": target["name"], "rows": 0, "batches": 0})
        task["rows"] += len(batch)
        task["batches"] += 1
    reviews = st["score_reviews"]
    reused = 0
    unresolved = {}
    for target, rows in scores.groups(st, mentions):
        active = (rows.keys() & reviews.keys()) - scheduled
        reused += len(active)
        for key in active:
            issues = reviews[key]["fields"].get("unresolved")
            if issues:
                item = unresolved.setdefault(target["id"], {"name": target["name"], "rows": 0})
                item["rows"] += len(issues)
    unavailable = {bid: {"name": st["by_id"][bid]["name"], "rows": count}
                   for bid, count in st.get("missed_sources", {}).items()
                   if bid in st["by_id"] and queue.reviewed(st["profiles"].get(bid))}
    unconfirmed = {}
    for bid, profile in st["profiles"].items():
        bench = st["by_id"].get(bid)
        if (bench and bench.get("parent") and queue.reviewed(profile)
                and "edition" in profile and profile["edition"] is None):
            unconfirmed[bid] = {"name": bench["name"], "rows": len(mentions.get(bid, {}).get("scores", []))}
    return {"queued": sum(t["rows"] for t in tasks.values()), "batches": len(batches),
            "benchmarks": len(tasks), "items": tasks, "reused": reused, "unresolved": unresolved,
            "unavailable_sources": unavailable, "unconfirmed_editions": unconfirmed}


def plan(state, cache, profile_limit=0):
    today = common.today()
    st = priority.load(state)
    mentions = priority.mentions(st, today)
    work = score_queue(st, mentions, today)
    work["criteria"] = scores.CRITERIA_ID
    work["document_criteria"] = scores.DOCUMENT_CRITERIA_ID
    version = queue.PROFILE_VERSION
    due = queue.profile_due(state, cache, version, today=today)
    selected = queue.select_profiles(due, profile_limit)
    priority.prepare_scores(st, mentions, today)
    research = verify.pending(st)
    papers = report_queue(st)
    _, inputs = evidence.inputs(st["benchmarks"], st["leaderboards"], st["model_cards"])
    targets = [b for b in st["benchmarks"] if queue.reviewed(st["profiles"].get(b["id"]))]
    saved = common.by_id(common.read_jsonl(state / "score_sources.jsonl"))
    discovery = evidence.due(state, targets, inputs, saved, today, st["profiles"])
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
                     "criteria": queue.PROFILE_CRITERIA, "upgrade_rows": sum(
                         i in st["by_id"] and queue.needs_backfill(r) for i, r in st["profiles"].items()),
                     "items": [{"id": b["id"], "name": b["name"], "reason": reason} for b, reason in due]},
        "reports": {"queued": len(papers), "items": [{"id": r["id"], **r["card"]} for r in papers]},
        "research": {"queued": len(research), "selected": min(len(research), verify.DAILY_LIMIT),
                     "items": [{"id": b["id"], "name": b["name"]} for b in research]},
        "evidence": {"due": len(discovery), "selected": min(len(discovery), evidence.DAILY_LIMIT),
                     "items": discovery[:evidence.DAILY_LIMIT]},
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
