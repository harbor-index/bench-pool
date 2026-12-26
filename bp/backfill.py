"""Re-evaluate existing candidates in data/work/backfill without publishing."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from bp import common, daily, priority, resolve, site_check
from bp.collect import announcements
from bp.judge import queue, release, scores, verify


def prepare(data, work):
    """Keep unpublished reviews and IDs in a separate workspace."""
    state = work / "state"
    if state.exists():
        raise SystemExit(f"{state} already exists. Continue with the next stage.")
    shutil.copytree(data / "state", state,
                    ignore=shutil.ignore_patterns("score_reviews.jsonl", "verification.jsonl", "series.jsonl"))
    common.write_jsonl(state / "series.jsonl", [])
    for name in ("task-scopes.json", "adapter-links.json", "priority-reviews.json"):
        if (data / name).exists():
            shutil.copy(data / name, work)
    ids = common.read_json(data / "ids.json")
    benches, merged = resolve.reconcile(common.read_jsonl(state / "benchmarks.jsonl"),
                                        common.read_json(state / "adapter.json")["rows"], ids)
    common.write_json(work / "ids.json", ids)
    common.write_jsonl(state / "benchmarks.jsonl", benches)
    common.say(f"{len(benches)} benchmarks, {len(merged)} duplicate IDs merged")


def selection(work, ids_file, *, reviewed=False):
    """Resolve requested IDs to their canonical benchmarks before selecting work."""
    state = work / "state"
    st = priority.load(state)
    profiles = st["profiles"]
    candidates = queue.source_index(state, st)
    if ids_file:
        merged = common.read_json(work / "ids.json")["merged"]
        ids = {resolve._final(i, merged) for i in queue.read_ids(None, ids_file)}
        if not ids or ids - candidates.keys():
            raise SystemExit(f"Check the selection. Unknown or unavailable IDs: {sorted(ids - candidates.keys())}")
        candidates = {i: candidates[i] for i in ids}
    if reviewed:
        eligible = [i for i in candidates if queue.reviewed(profiles.get(i))]
    else:
        eligible = [i for i, b in candidates.items() if queue.migration_due(b, profiles.get(i))]
    ranks = {r["id"]: (*priority.LEVELS, None).index(r["level"]) for r in common.read_jsonl(state / "priority.jsonl")}
    return sorted(eligible, key=lambda i: (ranks.get(i, len(priority.LEVELS)), i))


def report_ids(state, ids):
    benches = common.read_jsonl(state / "benchmarks.jsonl")
    match = priority.source_matcher(benches)
    by_id = common.by_id(benches)
    cards = announcements.entries(state, common.read_json(state / "model_cards.json")["benchmarks"])
    roots = {priority.top_of(i, by_id) for i in ids}
    selected = {(c["url"], c["model"]) for entry in cards if priority.top_of(match(entry), by_id) in roots
                for c in entry.get("cards", [])}
    return [r["id"] for r in common.read_jsonl(state / "release_reports.jsonl")
            if (r["card"]["url"], r["card"]["model"]) in selected]


def require_complete(work):
    pending = selection(work, None)
    if pending:
        raise SystemExit(f"{len(pending)} profiles pending: {', '.join(pending[:10])}")
    state = work / "state"
    ids = set(selection(work, None, reviewed=True))
    if not ids:
        raise SystemExit("No reviewed candidates")
    st = priority.load(state)
    reports = common.by_id(st["release_reports"])
    readings = common.by_id(st["release_readings"])
    for rid in report_ids(state, ids):
        report, row = reports[rid], readings.get(rid, {})
        if not release.current_reading(report, row) or row.get("prompt") != release.VERSION:
            raise SystemExit(f"Release report pending: {report['card']['url']}")
    mentions = {i: m for i, m in priority.mentions(st).items() if i in ids}
    if next(scores.batches(st, mentions, common.today()), None):
        raise SystemExit("External score reviews pending")
    priority.prepare_scores(st, mentions, common.today())
    if pending := verify.pending(st):
        raise SystemExit(f"{len(pending)} research assessments pending")


def usage(work):
    for path in sorted(work.glob("*.usage.jsonl")):
        rows = common.read_jsonl(path)
        totals = {k: sum(r.get(k) or 0 for r in rows) for k in ("input", "output", "cached", "reasoning")}
        missing = sum(r.get("input") is None or r.get("output") is None for r in rows)
        common.say(f"{path.stem}: {len(rows)} responses, {missing} missing usage, tokens {totals}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "sources", "reports", "catalogue", "profile", "scores", "verify", "export", "usage"))
    parser.add_argument("--apply", action="store_true", help="execute the selected stage")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--ids-file", type=Path)
    scope.add_argument("--all", action="store_true", help="include all eligible candidates")
    parser.add_argument("--workers", type=int)
    args = parser.parse_args(argv)
    stage = args.stage
    work = common.WORK / "backfill"
    state = work / "state"
    if stage == "usage":
        return usage(work)
    if stage == "catalogue" and not args.all:
        parser.error("Catalogue discovery requires --all")
    paid = stage in ("profile", "reports", "scores", "verify")
    if paid and not (args.ids_file or args.all):
        parser.error("Choose --ids-file or --all for model stages")
    if stage != "prepare" and not (state / "benchmarks.jsonl").is_file():
        parser.error("Prepare the local review first")
    if paid and stage != "reports":
        ids = selection(work, args.ids_file, reviewed=stage != "profile")
        common.say(f"{len(ids)} eligible benchmarks for {stage}")
        if not ids:
            return 0
    if not args.apply:
        common.say(f"Preview: {stage} in {work}. Use --apply to execute.")
        return 0
    if stage == "prepare":
        return prepare(common.DATA, work)

    def run(module, *params):
        env = dict(os.environ, BP_USAGE_FILE=str(work / f"{stage}.usage.jsonl"))
        return subprocess.call([sys.executable, "-m", "bp." + module, *map(str, params)], env=env)

    local = ("--state-dir", state)
    if stage == "sources":
        strict = ["--strict"] if args.all else []
        code = (run("collect.radar", *local, "--refresh", *strict)
                or run("collect.harbor", *local) or run("collect.boards", *local, *(["--all"] if args.all else [])))
        if code:
            return code
        cards = announcements.entries(state, common.read_json(state / "model_cards.json")["benchmarks"])
        count = sum(len(b.get("cards", [])) for b in cards)
        return run("collect.reports", *local, "--discover", "--limit", count, *strict)
    if stage == "catalogue":
        for label, (module, *params) in daily.catalogue_steps(state):
            if code := run(module.removeprefix("bp."), *params):
                return code
            if label == "screen" and queue.screen_due(resolve.candidate_file(state), state):
                raise SystemExit("Screening incomplete. Resume from the saved catalogue.")
        return 0
    if stage == "export":
        if args.all:
            require_complete(work)
            history = common.DATA / "priority-reviews.json"
            if history.exists():
                shutil.copy(history, work)
        out = work / "site"
        code = (run("link", "--state", state, "--scan-limit", 0, "--quiet")
                or run("priority", *local) or run("export", *local, "--out-dir", out))
        if not code:
            common.say(site_check.validate(out, state))
        return code

    if stage == "reports":
        if args.all:
            reports = [r["id"] for r in common.read_jsonl(state / "release_reports.jsonl")]
        else:
            requested = selection(work, args.ids_file) + selection(work, args.ids_file, reviewed=True)
            reports = report_ids(state, set(requested))
        if not reports:
            common.say("No matching reports")
            return 0
        return run("judge.release", *local, "--apply", "--backfill", "--charts", "--time-limit", 0,
                   "--limit", len(reports), "--ids", *reports)
    chosen = work / f"{stage}.txt"
    chosen.write_text("\n".join(ids) + "\n")
    if stage == "profile":
        finalize = ["--finalize-backfill"] if args.all else []
        code = run("judge", "run", *local, "--task", "profile", "--backfill",
                   "--ids-file", chosen, "--workers", args.workers or 10, *finalize)
        if not code and args.all and (pending := selection(work, None)):
            raise SystemExit(f"{len(pending)} profiles pending: {', '.join(pending[:10])}")
        return code
    if stage == "verify":
        return run("judge.verify", *local, "--apply", "--backfill", "--all", "--ids-file", chosen,
                   "--workers", args.workers or 4)
    boards = common.read_json(state / "leaderboards.json")["benchmarks"]
    if any(b.get("top") and "scores" not in b for b in boards):
        parser.error("Refresh leaderboard rows with the sources stage before reviewing scores")
    return run("judge.scores", *local, "--apply", "--backfill", "--all", "--ids-file", chosen,
               "--workers", args.workers or 4)
