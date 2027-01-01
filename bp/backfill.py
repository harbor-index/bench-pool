"""Re-evaluate existing candidates in data/work/backfill without publishing."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from bp import common, daily, links, priority, resolve, site_check
from bp.collect import announcements
from bp.judge import queue, records, release, scores, series, verify


def sync_settings(data, work):
    for name in ("task-scopes.json", "adapter-links.json", "priority-reviews.json"):
        if (data / name).is_file():
            shutil.copy(data / name, work)
        else:
            (work / name).unlink(missing_ok=True)


def merge_links(published, staged):
    """Paper lookups and catalogue lookups have separate refresh dates."""
    rows = (published, staged)
    merged = dict(max(rows, key=links.last_checked))
    paper = max(rows, key=lambda r: r.get("paper_checked", ""))
    merged.update({k: paper[k] for k in ("paper_checked", "paper_arxiv") if k in paper})
    found = {}
    for row in rows:
        for link in row["links"]:
            field = "paper_checked" if link.get("from") in links.PAPER_SOURCES else "checked"
            date = row.get(field, "")
            kind = link["kind"]
            if kind not in found or date > found[kind][0]:
                found[kind] = date, link
    merged["links"] = [link for _, link in found.values()]
    return merged


def prepare(data, work, *, fresh=False):
    """Keep unpublished reviews and IDs in a separate workspace."""
    state = work / "state"
    if state.exists():
        raise SystemExit(f"{state} already exists. Continue with the next stage.")
    outputs = ("profiles", "release_readings", "score_sources", "score_reviews", "verification", "series", "priority")
    ignore = shutil.ignore_patterns(*(name + ".jsonl*" for name in outputs)) if fresh else None
    shutil.copytree(data / "state", state, ignore=ignore)
    for name in outputs:
        (state / (name + ".jsonl")).touch(exist_ok=True)
    # A saved reading can outlive its source URL. Carry only the packets it still uses.
    sources = data / "raw/reviews/sources"
    if not fresh and sources.is_dir():
        target = records.directory(state) / "sources"
        target.mkdir(parents=True, exist_ok=True)
        digests = {row["input"] for row in common.read_jsonl(state / "profiles.jsonl")
                   if queue.reviewed(row) and row.get("input")}
        digests.update(d["input"] for row in common.read_jsonl(state / "score_sources.jsonl")
                       for d in row["documents"])
        for digest in digests:
            packet = sources / (digest + ".json.gz")
            if packet.is_file():
                shutil.copyfile(packet, target / packet.name)
    sync_settings(data, work)
    ids = common.read_json(data / "ids.json")
    benches, merged = resolve.reconcile(common.read_jsonl(state / "benchmarks.jsonl"),
                                        common.read_json(state / "adapter.json")["rows"], ids)
    common.write_json(work / "ids.json", ids)
    common.write_jsonl(state / "benchmarks.jsonl", benches)
    common.say(f"{len(benches)} benchmarks, {len(merged)} duplicate IDs merged")


def sync_daily(data, work):
    """Keep published IDs when daily and the unpublished catalogue added different entries."""
    sync_settings(data, work)
    live = common.read_json(data / "ids.json")
    staged = common.read_json(work / "ids.json")
    owners = live["by_record"]
    published = set(owners.values()) | set(live["merged"])
    shared = {bid for rid, bid in owners.items() if staged["by_record"].get(rid) == bid}
    displaced = published.intersection(staged["by_record"].values()) - shared
    for key in ("by_record", "by_key"):
        for name, bid in staged[key].items():
            if bid not in displaced:
                live[key].setdefault(name, bid)
    for old, bid in staged["merged"].items():
        if old not in published and bid not in displaced:
            live["merged"][old] = bid
    live["next"] = max(live["next"], staged["next"])
    common.write_json(work / "ids.json", live)

    state = work / "state"
    for name in ("benchmarks", "screen", "found_links"):
        path = state / f"{name}.jsonl"
        rows = common.by_id(common.read_jsonl(data / "state" / path.name))
        for row in common.read_jsonl(path):
            bid = row["id"]
            if name != "screen" and bid in displaced:
                continue
            if name == "found_links" and bid in rows and rows[bid] != row:
                row = merge_links(rows[bid], row)
            rows[bid] = row
        common.write_jsonl(path, list(rows.values()))
    if displaced:
        for name in ("profiles", "score_sources", "score_reviews", "verification", "series"):
            path = state / f"{name}.jsonl"
            key = "benchmark" if name == "score_reviews" else "id"
            common.write_jsonl(path, [r for r in common.read_jsonl(path) if r[key] not in displaced])
    shutil.copy(data / "state/adapter.json", state)
    common.write_jsonl(state / "signals.jsonl", common.read_jsonl(data / "state/signals.jsonl"))
    (work / "catalogue.ready").unlink(missing_ok=True)
    (work / "sources.ready").unlink(missing_ok=True)


def selection(work, ids_file, *, reviewed=False):
    """Resolve requested IDs to their canonical benchmarks before selecting work."""
    state = work / "state"
    st = priority.load(state)
    profiles = st["profiles"]
    candidates = st["by_id"] if reviewed else queue.source_index(state, st)
    if ids_file:
        merged = common.read_json(work / "ids.json")["merged"]
        ids = {resolve._final(i, merged) for i in queue.read_ids(None, ids_file)}
        if not ids or ids - candidates.keys():
            raise SystemExit(f"Check the selection. Unknown or unavailable IDs: {sorted(ids - candidates.keys())}")
        candidates = {i: candidates[i] for i in ids}
    if reviewed:
        eligible = [i for i, b in candidates.items() if series.eligible(b, st)]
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
        if report.get("status") == "unavailable" and report.get("last_error"):
            continue
        if not release.current_reading(report, row) or row.get("prompt") != release.VERSION:
            raise SystemExit(f"Release report pending: {report['card']['url']}")
    mentions = {i: m for i, m in priority.mentions(st).items() if i in ids}
    if next(scores.batches(st, mentions, common.today()), None):
        raise SystemExit("External score reviews pending")
    priority.prepare_scores(st, mentions, common.today())
    if pending := verify.pending(st):
        raise SystemExit(f"{len(pending)} research assessments pending")
    missing = ids - st["score_sources"].keys()
    if missing:
        raise SystemExit(f"{len(missing)} evidence searches pending")


def usage(work):
    for path in sorted(work.glob("*.usage.jsonl")):
        rows = common.read_jsonl(path)
        totals = {k: sum(r.get(k) or 0 for r in rows) for k in ("input", "output", "cached", "reasoning")}
        missing = sum(r.get("input") is None or r.get("output") is None for r in rows)
        common.say(f"{path.stem}: {len(rows)} responses, {missing} missing usage, tokens {totals}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "sync", "sources", "reports", "catalogue", "review",
                                          "profile", "scores", "verify", "export", "usage"))
    parser.add_argument("--apply", action="store_true", help="execute the selected stage")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--ids-file", type=Path)
    scope.add_argument("--all", action="store_true", help="include all eligible candidates")
    parser.add_argument("--workers", type=int)
    args = parser.parse_args(argv)
    stage = args.stage
    work = common.WORK / "backfill"
    if stage == "usage":
        return usage(work)
    if stage == "catalogue" and not args.all:
        parser.error("catalogue requires --all")
    if stage in ("review", "profile", "reports", "scores", "verify") and not (args.ids_file or args.all):
        parser.error("Choose --ids-file or --all for model stages")
    if stage != "prepare" and not (work / "state/benchmarks.jsonl").is_file():
        parser.error("Prepare the local review first")
    if stage == "review" and args.apply:
        if args.all:
            sync_settings(common.DATA, work)
        # Reading a family result can supply the first source for another edition.
        while True:
            code = run_stage("profile", work, args) or run_stage("scores", work, args)
            if code:
                return code
            if not selection(work, args.ids_file):
                return run_stage("verify", work, args)
    return run_stage(stage, work, args)


def run_stage(stage, work, args):
    state = work / "state"
    if stage in ("profile", "scores", "verify"):
        ids = selection(work, args.ids_file, reviewed=stage != "profile")
        common.say(f"{len(ids)} eligible benchmarks for {stage}")
        if not ids:
            return 0
    if not args.apply:
        common.say(f"Preview: {stage} in {work}. Use --apply to execute.")
        return 0
    if stage == "prepare":
        return prepare(common.DATA, work, fresh=args.all)
    if stage == "sync":
        return sync_daily(common.DATA, work)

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
        return run("collect.reports", *local, "--discover", *strict)
    if stage == "catalogue":
        for label, (module, *params) in daily.catalogue_steps(state):
            if code := run(module.removeprefix("bp."), *params):
                return code
            if label == "screen" and queue.screen_due(resolve.candidate_file(state), state):
                raise SystemExit("Screening incomplete. Resume from the saved catalogue.")
        return 0
    if stage == "export":
        if args.all:
            sync_settings(common.DATA, work)
            require_complete(work)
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
        if not code and (args.all or args.stage == "review"):
            pending = sorted(set(ids).intersection(selection(work, args.ids_file)))
            if pending:
                raise SystemExit(f"{len(pending)} profiles pending: {', '.join(pending[:10])}")
        return code
    if stage == "verify":
        return run("judge.verify", *local, "--apply", "--backfill", "--all", "--ids-file", chosen,
                   "--workers", args.workers or 4)
    boards = common.read_json(state / "leaderboards.json")["benchmarks"]
    if any(b.get("top") and "scores" not in b for b in boards):
        raise SystemExit("Refresh leaderboard rows with the sources stage before reviewing scores")
    return (run("collect.evidence", *local, "--backfill", "--ids-file", chosen)
            or run("judge.scores", *local, "--apply", "--backfill", "--all", "--ids-file", chosen,
                   "--workers", args.workers or 4))
