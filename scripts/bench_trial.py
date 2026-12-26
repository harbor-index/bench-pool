"""Blind, isolated review of a fixed set of published evaluations."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import json
import os
import shutil
import sys
import traceback

from bp import common, export, link, links, priority, resolve, site_check
from bp.collect import boards, radar
from bp.judge import api, packets, queue, runner, scores, verify

ROOT = common.WORK / "fresh"
STATE = ROOT / "state"
REPORT = ROOT / "report"
WORKERS = 2
# Select by source record and exact title. Catalogue IDs are assigned at resolution.
SAMPLE = [
    ('ARC-AGI', 'lb-arcagi'),
    ('ARC-AGI-1', 'al-arcagi1'),
    ('ARC-AGI v2', 'al-arcagi2'),
    ('ARC-AGI-3', 'al-arcagi3'),
    ('Terminal-Bench', 'lb-terminalbench'),
    ('Terminal-Bench 2.1', 'lb-terminalbench21'),
    ('Terminal-Bench 3.0', 'lb-terminalbench30'),
    ('Terminal-Bench 4.0', 'lb-terminalbench4dot0'),
    ('Terminal-Bench 4.1', 'lb-terminalbench4dot1'),
    ('Terminal-Bench Science', 'lb-terminalbenchscience'),
    ('DeepSWE', 'lb-deepswe'),
    ('DeepSWE 1.1', 'lb-deepswe11'),
    ('GPQA', 'lb-gpqa'),
    ('GPQA diamond', 'lb-gpqadiamond'),
    ('SQuAD', 'r-2114287a05'),
    ('SQuAD 2.0', 'lb-squadv2'),
    ('RoboTeam', 'arxiv-2611-22138'),
    ('PersonaCodeBench', 'arxiv-2611-05739'),
    ('GSM8K', 'lb-gsm8k'),
    ('AudioBench', 'r-d98cb40ac5'),
    ('RescheduleBench', 'r-237512b6a8'),
    ('Agent Terminal Tasks', 'r-7ab32f0803'),
    ('Browser Agents Benchmark', 'r-258391626d'),
    ('LLM Reliability Benchmark', 'r-44153c23e3'),
]
EDITIONS = {"lb-terminalbench4dot0", "lb-terminalbench4dot1"}


def discover():
    STATE.mkdir()
    for name in ("ids.json", "task-scopes.json", "adapter-links.json"):
        shutil.copy(common.DATA / name, ROOT)
    for name in ("benchmarks.jsonl", "screen.jsonl", "harbor.json", "adapter.json",
                 "model_cards.json", "leaderboards.json", "release_reports.jsonl", "release_readings.jsonl",
                 "announcements.json", "adapter_prs.jsonl", "harbor_status.jsonl"):
        shutil.copy(common.STATE / name, STATE)
    sample_rids = {rid for _, rid in SAMPLE if rid.startswith("r-")}
    first_seen = {row["first_seen"][:10] for row in common.read_jsonl(STATE / "benchmarks.jsonl")
                  if sample_rids.intersection(row["rids"]) and row.get("first_seen")}
    for day in sorted(first_seen | {"2026-09-22", "2026-10-14", "2026-11-05", "2026-11-18"}):
        print("Radar", day, radar.get_snapshot(date.fromisoformat(day)))

    names = {common.norm(name.replace(".", "-")) for name, _ in SAMPLE}
    hub = [row for row in common.read_json(STATE / "harbor.json")["hub"]
           if common.norm(row["slug"].split("/")[-1]) in names]
    catalogue = boards.evaluations

    def within_sample(html):
        urls = catalogue(html)
        common.write_json(REPORT / "catalogue.json", urls)
        return [u for u in urls if common.norm(u.split("/")[-1].removesuffix("-aa")) in names]

    boards.evaluations = within_sample
    data, stats = boards.refresh({}, hub, common.today(), limit=len(SAMPLE))
    common.write_json(STATE / "boards.json", data)
    common.write_json(REPORT / "boards.json", stats)
    resolve.main(["--state-dir", str(STATE)])


def progress(*parts):
    print(*parts, file=sys.__stdout__, flush=True)


def record(label, counts, code):
    stats = dict(counts)
    stats["status"] = "unavailable" if code == 3 else "incomplete" if code or stats.get("remaining") or stats.get("unresolved") else "done"
    path = REPORT / "stages.json"
    common.write_json(path, {**common.read_json(path, {}), label: stats})
    progress(label, stats["status"])
    if stats["status"] != "done" and not (label.endswith("scores") and code != 3):
        raise SystemExit("Review stage incomplete")


def screen():
    records = resolve.candidate_file(STATE)
    selected = [r["rid"] for r in common.read_jsonl(records) if r["rid"] in EDITIONS]
    if len(selected) != 2:
        raise SystemExit("Expected two new release leads")
    counts, code = runner.run_screen(STATE, records, 2, selected, True, workers=1, restricted=True)
    record("screen", counts, code)
    if code or counts["ok"] + counts["fixed"] != 2:
        raise SystemExit("Release screening incomplete")


def prepare():
    for name, _ in SAMPLE:
        links.main(["--state-dir", str(STATE), "--only", name, "--paper-limit", "0", "--quiet"])
    resolve.main(["--state-dir", str(STATE)])
    rows = common.read_jsonl(STATE / "benchmarks.jsonl")
    selected = {}
    for name, rid in SAMPLE:
        matches = [b for b in rows if b["name"] == name and rid in b["rids"]]
        if len(matches) != 1:
            raise SystemExit(f"Source identity unresolved: {name} ({rid})")
        bench = matches[0]
        paper = packets.arxiv_of(bench)
        selected[bench["id"]] = {"name": name, "rid": rid, "paper": paper}
    if len(selected) != len(SAMPLE):
        raise SystemExit("Overlapping sample identities")
    common.write_json(ROOT / "sample.json", selected)
    prepare_pages()


def prepare_pages():
    selected = list(selection())
    cache = packets.Cache(ROOT / "pages")
    batch = queue.profile_due(STATE, cache, queue.PROFILE_VERSION, selected, restricted=True, backfill=True)
    if {b["id"] for b, _ in batch} != set(selected):
        raise SystemExit("Profile scope does not match the sample")

    def fetch(item):
        b, _ = item
        doc = packets.build(b, cache)
        return {"id": b["id"], "input": doc["input"], "read": doc["read"], "chars": doc["chars"]}

    with ThreadPoolExecutor(4) as pool:
        path = REPORT / "packets.json"
        common.write_json(path, common.read_json(path, []) + list(pool.map(fetch, batch)))


def selection():
    sample = common.read_json(ROOT / "sample.json")
    if len(sample) != len(SAMPLE) or {(s["name"], s["rid"]) for s in sample.values()} != set(SAMPLE):
        raise SystemExit("Sample mismatch")
    return sample


def profiles(stage):
    selected = list(selection())
    expected = len(selected)
    cache = packets.Cache(ROOT / "pages", offline=True)
    counts, code = runner.run_profile(STATE, cache, expected, selected, False, workers=WORKERS,
                                      restricted=True, backfill=True)
    counts["remaining"] = expected - counts["ok"] - counts["fixed"] - counts["unreadable"]
    record(stage, counts, code)


def judge(stage, main):
    ids = ROOT / "selection.ids"
    ids.write_text("\n".join(selection()))
    with redirect_stdout(StringIO()) as log:
        code = main(["--state-dir", str(STATE), "--ids-file", str(ids), "--limit", "80" if main == scores.main else "32",
                     "--workers", str(WORKERS), "--apply", "--backfill"])
    print(log.getvalue())
    summary = log.getvalue().splitlines()[-1].removeprefix("RESULT ")
    record(stage, json.loads(summary), code)


def snapshot(stage):
    if link.main(["--state", str(STATE), "--scan-limit", "0", "--quiet"]):
        raise SystemExit("Adapter linking failed")
    out = ROOT / "site"
    priority.main(["--state-dir", str(STATE)])
    export.main(["--state-dir", str(STATE), "--out-dir", str(out)])
    summary = site_check.validate(out, STATE)
    selected = set(selection())
    priorities = common.by_id(common.read_jsonl(STATE / "priority.jsonl"))
    details = common.read_json(out / "details.json")
    rows = {bid: priorities.get(bid) or details.get(bid, {}).get("assessment") for bid in sorted(selected)}
    common.write_json(REPORT / f"{stage}-assessments.json", rows)
    missing = [bid for bid, row in rows.items() if not row or not row.get("verification")]
    common.write_json(REPORT / "site.json", {**summary, "missing_assessments": missing})
    progress("Validated", len(rows), "records,", summary["suggestions"], "candidate suggestions")
    if missing:
        progress("Assessments not available:", len(missing))


def run(stage):
    os.environ["BP_USAGE_FILE"] = str(ROOT / "usage.jsonl")
    if stage in ("screen", "profiles", "scores", "verify") and not api.configured():
        raise SystemExit("Missing model configuration")
    if stage == "discover":
        discover()
    elif stage == "screen":
        screen()
    elif stage == "prepare":
        prepare()
    elif stage == "profiles":
        profiles(stage)
    elif stage == "scores":
        judge("scores", scores.main)
    elif stage == "verify":
        judge("verify", verify.main)
    elif stage == "export":
        snapshot("fresh")
    else:
        raise SystemExit("Unexpected stage")


if __name__ == "__main__":
    REPORT.mkdir(exist_ok=True, parents=True)
    with (ROOT / "private.log").open("a") as log, redirect_stderr(log), redirect_stdout(log):
        try:
            run(sys.argv[1])
        except BaseException:
            traceback.print_exc()
            sys.exit(1)
