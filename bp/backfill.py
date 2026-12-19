"""Re-evaluate existing candidates in data/work/backfill without publishing."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from bp import common, priority, resolve, site_check
from bp.judge import queue, release, scores


def prepare(data, work):
    """Use the existing catalogue without rediscovering or screening it."""
    state = work / "state"
    if state.exists():
        raise SystemExit(f"{state} already exists. Continue with the next stage.")
    shutil.copytree(data / "state", state)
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
    profiles = common.by_id(common.read_jsonl(state / "profiles.jsonl"))
    roots = {b["id"] for b in queue.benchmarks(state)}
    if ids_file:
        merged = common.read_json(work / "ids.json")["merged"]
        ids = {resolve._final(i, merged) for i in queue.read_ids(None, ids_file)}
        if not ids or ids - roots:
            raise SystemExit(f"Check the selection. Unknown root IDs: {sorted(ids - roots)}")
        roots = ids
    if reviewed:
        version, _ = queue.prompt("profile")
        eligible = [i for i in roots if common.has_profile_source(profiles.get(i))
                    and profiles[i]["include"] == "yes" and profiles[i]["judged_by"]["prompt"] == version]
    else:
        eligible = [i for i in roots if queue.needs_backfill(profiles.get(i))]
    ranks = {r["id"]: priority.LEVELS.index(r["level"]) for r in common.read_jsonl(state / "priority.jsonl")}
    return sorted(eligible, key=lambda i: (ranks.get(i, len(priority.LEVELS)), i))


def report_ids(state, ids):
    benches = common.read_jsonl(state / "benchmarks.jsonl")
    match = priority.source_matcher(benches)
    by_id = common.by_id(benches)
    cards = common.read_json(state / "model_cards.json")["benchmarks"]
    selected = {(c["url"], c["model"]) for entry in cards if priority.top_of(match(entry), by_id) in ids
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
        if (report.get("last_error") or row.get("status") == "failed" or row.get("prompt") != release.VERSION
                or row.get("sha256") != report.get("sha256") or row.get("card") != report["card"]):
            raise SystemExit(f"Release report pending: {report['card']['url']}")
    mentions = {i: m for i, m in priority.mentions(st).items() if i in ids}
    if next(scores.batches(st, mentions, common.today()), None):
        raise SystemExit("External score reviews pending")


def usage(work):
    for path in sorted(work.glob("*.usage.jsonl")):
        rows = common.read_jsonl(path)
        totals = {k: sum(r.get(k) or 0 for r in rows) for k in ("input", "output", "cached", "reasoning")}
        missing = sum(r.get("input") is None or r.get("output") is None for r in rows)
        common.say(f"{path.stem}: {len(rows)} responses, {missing} missing usage, tokens {totals}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "sources", "profile", "reports", "scores", "export", "usage"))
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
    paid = stage in ("profile", "reports", "scores")
    if paid and not (args.ids_file or args.all):
        parser.error("Choose --ids-file or --all for model stages")
    if stage != "prepare" and not (state / "benchmarks.jsonl").is_file():
        parser.error("Prepare the local review first")
    if paid:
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
        code = run("collect.radar", *local, "--no-snapshots", "--refresh", *strict)
        if code:
            return code
        cards = common.read_json(state / "model_cards.json")["benchmarks"]
        count = sum(len(b.get("cards", [])) for b in cards)
        return run("collect.reports", *local, "--limit", count, *strict)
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
        reports = report_ids(state, set(ids))
        if not reports:
            common.say("No matching reports")
            return 0
        return run("judge.release", *local, "--apply", "--charts", "--time-limit", 0,
                   "--limit", len(reports), "--ids", *reports)
    chosen = work / f"{stage}.txt"
    chosen.write_text("\n".join(ids) + "\n")
    if stage == "profile":
        code = run("judge", "run", *local, "--task", "profile", "--backfill",
                   "--ids-file", chosen, "--workers", args.workers or 10)
        if not code and args.all and (pending := selection(work, None)):
            raise SystemExit(f"{len(pending)} profiles pending: {', '.join(pending[:10])}")
        return code
    boards = common.read_json(state / "leaderboards.json")["benchmarks"]
    if any(b.get("top") and "scores" not in b for b in boards):
        parser.error("Refresh leaderboard rows with the sources stage before reviewing scores")
    return run("judge.scores", *local, "--apply", "--all", "--ids-file", chosen,
               "--workers", args.workers or 4)
