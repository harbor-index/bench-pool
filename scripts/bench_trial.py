"""Blind, isolated review of a fixed set of published evaluations."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import gzip
import json
import os
import shutil
import sys
import traceback

from bp import common, export, links, priority, resolve, site_check
from bp.collect import boards, radar
from bp.judge import api, packets, queue, records, runner, scores, store, verify
from bp.judge.reader import Reader

FRESH = os.getenv("TRIAL_SET") == "fresh"
ROOT = common.WORK / ("fresh" if FRESH else "trial")
STATE = ROOT / "state"
REPORT = ROOT / "report"
WORKERS = 2
# Select by source record and exact title. Catalogue IDs are assigned at resolution.
SAMPLE = [
    ("Terminal-Bench 4.1", "lb-terminalbench4dot1"),
    ("Terminal-Bench Science", "lb-terminalbenchscience"),
    ("GameHorizon-Bench", "arxiv-2609-25001"),
    ("ForecastBench", "lb-forecastbench"),
    ("ATLAS-Finance", "arxiv-2611-22085"),
    ("V*Bench", "r-5447af3219"),
    ("VBench", "lb-vbench"),
    ("HMMT 2025", "lb-hmmt2025"),
    ("DeepSWE 1.1", "lb-deepswe11"),
    ("ARC-AGI-1", "al-arcagi1"),
    ("Terminal-Bench 4.0", "lb-terminalbench4dot0"),
    ("MT-Bench", "lb-mtbench"),
    ("ReplayBench", "arxiv-2610-16333"),
    ("PersonaCodeBench", "arxiv-2611-05739"),
    ("RoboTeam", "arxiv-2611-22138"),
    ("SEAM", "arxiv-2611-22971"),
    ("3DCodeBench", "lb-3dcodebench"),
    ("SEAM", "r-af7596b24a"),
    ("Spider", "lb-spider"),
    ("SciBench", "r-78fabec81a"),
    ("MedMCQA", "r-5267076ff9"),
    ("HarmBench", "lb-harmbench"),
    ("WebArena", "lb-webarena"),
    ("AudioBench", "r-d98cb40ac5"),
    ("AlpacaEval 2.0", "lb-alpacaeval20"),
    ("HaluEval", "r-1ab81207c5"),
    ("CrowS-Pairs", "r-a4a20b37b0"),
    ("StereoSet", "r-737ef614b6"),
    ("VLMsAreBlind", "lb-vlmsareblind"),
    ("MathQA", "r-b67b5c8eb2"),
]
# Reference identifiers distinguish similarly named studies. Report any missing lookup.
PAPERS = {"r-5447af3219": "2312.14135", "lb-vbench": "2311.17982",
          "arxiv-2611-22971": "2611.22971", "r-af7596b24a": "2508.18179"}
PILOT = {"lb-terminalbench4dot1", "lb-terminalbench4dot0", "lb-terminalbenchscience",
         "r-737ef614b6", "arxiv-2611-05739", "arxiv-2611-22138"}
REPEAT = {"lb-forecastbench", "arxiv-2610-16333", "r-737ef614b6", "lb-alpacaeval20",
          "arxiv-2611-22971", "r-78fabec81a", "lb-terminalbench4dot1", "lb-terminalbenchscience",
          "arxiv-2609-25001", "arxiv-2611-22138"}
LIVE = {"lb-terminalbench4dot1", "lb-terminalbench4dot0", "lb-terminalbenchscience",
        "arxiv-2609-25001", "r-5447af3219", "lb-vbench"}
if FRESH:
    SAMPLE = [(name, rid) for name, rid in SAMPLE if rid in LIVE]
EDITIONS = {"lb-terminalbench4dot0", "lb-terminalbench4dot1"}


def discover():
    STATE.mkdir()
    for name in ("ids.json", "task-scopes.json"):
        shutil.copy(common.DATA / name, ROOT)
    for name in ("benchmarks.jsonl", "screen.jsonl", "harbor.json", "adapter.json",
                 "model_cards.json", "leaderboards.json", "release_reports.jsonl", "release_readings.jsonl",
                 "announcements.json"):
        shutil.copy(common.STATE / name, STATE)
    if not FRESH:
        shutil.copy(common.STATE / "found_links.jsonl", STATE)
    for day in ("2026-09-22", "2026-10-14", "2026-11-05", "2026-11-18"):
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
    names = [name for name, _ in SAMPLE] if FRESH else ("V*Bench", "VBench", "SEAM", "ARC-AGI-1")
    for name in names:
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
        if rid in PAPERS and paper and paper != PAPERS[rid]:
            raise SystemExit(f"Source identity conflict: {name}")
        selected[bench["id"]] = {"name": name, "rid": rid, "paper": paper}
    if len(selected) != len(SAMPLE):
        raise SystemExit("Overlapping sample identities")
    common.write_json(ROOT / "sample.json", selected)
    prepare_pages("fresh" if FRESH else "pilot")


def prepare_pages(stage):
    selected = stage_ids(stage)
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


def stage_ids(stage):
    selected = [bid for bid, sample in selection().items() if FRESH or (sample["rid"] in PILOT) == (stage == "pilot")]
    expected = {"pilot": 6, "rest": 24, "fresh": 6}[stage]
    if len(selected) != expected:
        raise SystemExit("Incorrect profile scope")
    return selected


def profiles(stage):
    selected = stage_ids(stage)
    expected = len(selected)
    cache = packets.Cache(ROOT / "pages", offline=True)
    counts, code = runner.run_profile(STATE, cache, expected, selected, False, workers=WORKERS,
                                      restricted=True, backfill=True)
    counts["remaining"] = expected - counts["ok"] - counts["fixed"] - counts["unreadable"]
    record(stage, counts, code)
    return selected


def judge(stage, main, selected=None):
    ids = ROOT / "selection.ids"
    ids.write_text("\n".join(selected or selection()))
    with redirect_stdout(StringIO()) as log:
        code = main(["--state-dir", str(STATE), "--ids-file", str(ids), "--limit", "60" if main == scores.main else "30",
                     "--workers", str(WORKERS), "--apply", "--backfill"])
    print(log.getvalue())
    summary = log.getvalue().splitlines()[-1].removeprefix("RESULT ")
    record(stage, json.loads(summary), code)


def snapshot(stage):
    out = ROOT / "site"
    priority.main(["--state-dir", str(STATE)])
    export.main(["--state-dir", str(STATE), "--out-dir", str(out)])
    summary = site_check.validate(out, STATE)
    selected = set(stage_ids("pilot")) if stage == "pilot" else set(selection())
    priorities = common.by_id(common.read_jsonl(STATE / "priority.jsonl"))
    details = common.read_json(out / "details.json")
    rows = {bid: priorities.get(bid) or details.get(bid, {}).get("assessment") for bid in sorted(selected)}
    common.write_json(REPORT / f"{stage}-assessments.json", rows)
    missing = [bid for bid, row in rows.items() if not row or not row.get("verification")]
    common.write_json(REPORT / "site.json", {**summary, "missing_assessments": missing})
    if stage == "pilot" and missing:
        raise SystemExit("Incomplete pilot assessments")


def repeat(stage):
    with gzip.open(records.directory(STATE) / "verify-checks.jsonl.gz", "rt") as stream:
        initial = {r["benchmark"]: r for r in map(json.loads, stream) if r.get("validated")}
    with gzip.open(records.directory(STATE) / "verify.jsonl.gz", "rt") as stream:
        requests = {r["request_id"]: r for r in map(json.loads, stream) if not r["error"]}
    ids = [bid for bid, s in selection().items() if s["rid"] in REPEAT]
    if len(ids) != 10 or not set(ids) <= initial.keys():
        raise SystemExit("Missing baseline for repeat")
    st = priority.load(STATE)

    reader = Reader(stage, verify.SYSTEM, state=STATE, waits=())

    def one(bid):
        request_id = initial[bid]["request_id"]
        original = requests[request_id]
        message = original["request"]
        bench = st["by_id"][bid]
        profile = st["profiles"][bid]
        if records.request_id(verify.SYSTEM, message) != request_id or original["source_input"] != profile["input"]:
            raise SystemExit("Baseline changed")
        data = json.loads(message)

        def parse(reply):
            answer = store.parse_json(reply, dict)
            return verify.validate(answer, verify.material(bench, profile), data["peers"], data["sources"],
                                   verify.reference_for(bench, st))

        try:
            result = reader.ask(f"{stage} {bid}", message, parse, benchmark=bid,
                                source_input=profile["input"], request_id=request_id)
            return {"level": verify.level(result), "validated": result}
        except (api.Unavailable, api.CallError, ValueError) as error:
            return {"error": str(error)}

    with ThreadPoolExecutor(WORKERS) as pool:
        rows = list(pool.map(one, ids))
    checks = [{"benchmark": bid, "request_id": initial[bid]["request_id"], **row}
              for bid, row in zip(ids, rows)]
    common.write_json(REPORT / f"{stage}.json", checks)
    record(stage, {"attempted": len(ids), "ok": sum("validated" in r for r in rows),
                   "failed": sum("error" in r for r in rows)},
           3 if reader.stopped.is_set() else 0)


def run(stage):
    if stage == "discover":
        return discover()
    if stage == "prepare":
        return prepare()
    if stage == "prepare-rest":
        return prepare_pages("rest")
    if not api.configured():
        raise SystemExit("Missing model configuration")
    os.environ["BP_USAGE_FILE"] = str(ROOT / "usage.jsonl")
    if stage == "screen":
        screen()
    elif stage == "pilot":
        selected = profiles(stage)
        judge("pilot-scores", scores.main, selected)
        judge("pilot-verify", verify.main, selected)
        snapshot(stage)
    elif stage == "rest":
        profiles(stage)
    elif stage == "scores":
        judge("scores", scores.main)
    elif stage == "verify":
        judge("verify", verify.main)
        snapshot(stage)
    elif stage in ("repeat-1", "repeat-2"):
        repeat(stage)
    elif stage == "fresh" and FRESH:
        profiles(stage)
        judge("scores", scores.main)
        judge("verify", verify.main)
        snapshot(stage)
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
