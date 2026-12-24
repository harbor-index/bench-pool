"""Blind, isolated review of a fixed set of published evaluations."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import json
import os
import random
import shutil
import sys

from bp import common, links, priority, resolve
from bp.collect import boards, radar
from bp.judge import api, packets, queue, runner, scores, verify

ROOT = common.WORK / "trial"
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
EDITIONS = {name: f"https://www.tbench.ai/news/{name.lower().replace(' ', '-').replace('.', '-')}"
            for name, _ in SAMPLE if name.startswith("Terminal-Bench 4.")}


def discover():
    STATE.mkdir(parents=True)
    for name in ("ids.json", "task-scopes.json"):
        shutil.copy(common.DATA / name, ROOT)
    for name in ("benchmarks.jsonl", "screen.jsonl", "found_links.jsonl", "harbor.json", "adapter.json",
                 "model_cards.json", "leaderboards.json", "release_reports.jsonl", "release_readings.jsonl",
                 "announcements.json"):
        shutil.copy(common.STATE / name, STATE)
    for day in ("2026-09-22", "2026-10-14", "2026-11-05", "2026-11-18"):
        print("Radar", day, radar.get_snapshot(date.fromisoformat(day)))

    pages = {}
    def collect(url, fetch):
        try:
            item = fetch()
            pages[url] = {"success": common.today().isoformat(), "data": [item]}
            print("Read", item["name"], len(item["scores"]), "scores")
        except (common.FetchError, ValueError, KeyError, TypeError) as err:
            print("Board unavailable", url, type(err).__name__)

    for slug in ("terminalbench-4-1", "terminalbench-4-0", "terminal-bench-science", "atlas-finance-aa"):
        url = f"{boards.AA}/{slug}"
        collect(url, lambda: boards.artificial_analysis(url, common.fetch_text(url, timeout=25, tries=2)))
    for package in ("terminal-bench-science/terminal-bench-science", "handshake-ai/atlas-finance"):
        url = f"{boards.HUB_PAGE}/{package}"
        try:
            names = boards.hub_names(package, common.fetch_text(url, timeout=25, tries=2))
        except common.FetchError:
            print("Hub catalogue unavailable", url)
            continue
        for name in names:
            collect(boards.hub_url(package, name), lambda: boards.hub_board(package, name))
    common.write_json(STATE / "boards.json", {"pages": pages})
    # If a leaderboard is down, let the screen read the primary release instead.
    catalogue = common.read_json(STATE / "leaderboards.json")
    for name, url in EDITIONS.items():
        if name not in {p["data"][0]["name"] for p in pages.values()}:
            catalogue["benchmarks"].append({"name": name, "source": "Official release", "url": url,
                                             "description": packets._page(url)["text"][:1200]})
            print("Using release announcement", name)
    common.write_json(STATE / "leaderboards.json", catalogue)
    resolve.main(["--state-dir", str(STATE)])


def progress(*parts):
    print(*parts, file=sys.__stdout__, flush=True)


def record(label, counts, code):
    stats = dict(counts)
    stats["status"] = "unavailable" if code == 3 else "incomplete" if code or stats.get("remaining") else "done"
    path = REPORT / "stages.json"
    common.write_json(path, {**common.read_json(path, {}), label: stats})
    progress(label, stats)
    if code == 3:
        raise SystemExit("Model unavailable")
    return stats["status"] == "done"


def screen():
    records = resolve.candidate_file(STATE)
    selected = [r["rid"] for r in common.read_jsonl(records) if r["title"] in EDITIONS]
    if len(selected) != 2:
        raise SystemExit("Expected two new release leads")
    counts, code = runner.run_screen(STATE, records, 2, selected, True, workers=1, restricted=True)
    record("screen", counts, code)
    if code or counts["ok"] + counts["fixed"] != 2:
        raise SystemExit("Release screening incomplete")


def prepare():
    for name in ("V*Bench", "VBench", "SEAM", "ARC-AGI-1"):
        links.main(["--state-dir", str(STATE), "--only", name, "--paper-limit", "0", "--quiet"])
    resolve.main(["--state-dir", str(STATE)])
    rows = common.read_jsonl(STATE / "benchmarks.jsonl")
    selected = {}
    for name, rid in SAMPLE:
        matches = [b for b in rows if b["name"] == name and rid in b["rids"]]
        if len(matches) != 1:
            raise SystemExit(f"Source identity unresolved: {name} ({rid})")
        bench = matches[0]
        paper = PAPERS.get(rid)
        if paper and packets.arxiv_of(bench) not in (None, paper):
            raise SystemExit(f"Source identity conflict: {name}")
        hint = paper if paper and not packets.arxiv_of(bench) else None
        if hint:
            bench["links"].append({"kind": "paper", "url": f"https://arxiv.org/abs/{hint}"})
        selected[bench["id"]] = {"name": name, "rid": rid, "supplied_paper": hint}
    if len(selected) != 30:
        raise SystemExit("Expected 30 distinct evaluations")
    common.write_jsonl(STATE / "benchmarks.jsonl", rows)
    common.write_json(ROOT / "sample.json", selected)
    cache = packets.Cache(ROOT / "pages")
    batch = queue.profile_due(STATE, cache, queue.PROFILE_VERSION, list(selected), restricted=True)
    if {b["id"] for b, _ in batch} != set(selected):
        raise SystemExit("Profile scope does not match the sample")

    def fetch(item):
        b, _ = item
        doc = packets.build(b, cache)
        print(b["id"], b["name"], doc["chars"]["total"], "characters,", len(doc["read"]["pages"]), "sources")

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(fetch, batch))


def results(state, ids):
    st = priority.load(state)
    mentions = priority.mentions(st)
    scores.apply_reviews(st, mentions)
    rows = common.by_id(list(priority.assessments(st, mentions, common.today(), children=False)))
    rows.update(priority.edition_rows(st, mentions, common.today()))
    sample = common.read_json(ROOT / "sample.json")
    out = []
    for bid in ids:
        profile = st["profiles"].get(bid, {})
        row = rows.get(bid, {})
        review = row.get("verification") or {}
        best = row.get("best") or {}
        edition = profile.get("edition") or {}
        evidence = row.get("score_evidence", [])
        out.append({
            **sample[bid], "id": bid, "include": profile.get("include"), "why_not": profile.get("why_not"),
            "profile_input": profile.get("input"), "read": profile.get("read"), "task_count": profile.get("tasks_count"),
            "edition": edition.get("name"), "compared_to": edition.get("compared_to"),
            "relationship": profile.get("relationship"), "parent": st["by_id"][bid].get("parent"),
            "priority": row.get("level"), "research": {k: review.get(k) for k in (*verify.OPTIONS, "note", "gap", "difference")},
            "evidence": {k: v["urls"] for k, v in review.get("evidence", {}).items()},
            "score_pct": row.get("score_pct"), "saturation": row.get("saturation"),
            "best": {k: best.get(k) for k in ("model", "agent", "version", "source", "url", "metric", "protocol")},
            "score_decisions": Counter(e.get("excluded") or "accepted" for e in evidence),
            "external_reviewed": sum(r["benchmark"] == bid for r in st["score_reviews"].values()),
        })
    return out


def review():
    ids = list(common.read_json(ROOT / "sample.json"))
    if len(ids) != 30:
        raise SystemExit("Invalid trial size")
    repeat = random.Random(20261224).sample(ids, 6)
    cache = packets.Cache(ROOT / "pages", offline=True)
    repeat_state = ROOT / "repeat"
    shutil.copytree(STATE, repeat_state)
    complete = True
    for name, state, sample in (("first", STATE, ids), ("repeat", repeat_state, repeat)):
        selection = ROOT / f"{name}.ids"
        selection.write_text("\n".join(sample))
        arguments = ["--state-dir", str(state), "--ids-file", str(selection), "--workers", str(WORKERS),
                     "--apply", "--backfill"]
        progress(name, len(sample), "profiles")
        counts, code = runner.run_profile(state, cache, len(sample), sample, False, workers=WORKERS,
                                          restricted=True, backfill=True)
        counts["remaining"] = counts["queued"] - counts["ok"] - counts["fixed"] - counts["unreadable"]
        complete &= record(f"{name} profiles", counts, code)
        if counts["selected"] != len(sample):
            raise SystemExit("Unexpected profile selection")
        if name == "repeat":
            # Keep the same comparison pool without carrying over any assessment for the six.
            peers = [p for p in common.read_jsonl(STATE / "profiles.jsonl") if p["id"] not in repeat]
            common.write_jsonl(state / "profiles.jsonl", peers + common.read_jsonl(state / "profiles.jsonl"))
        # Complete every batch within the explicit ID list in both passes.
        for stage, main, extra in (("scores", scores.main, ["--all"]), ("research", verify.main, [])):
            label = f"{name} {stage}"
            progress(label)
            with redirect_stdout(StringIO()) as log:
                code = main(arguments + extra)
            summary = log.getvalue().splitlines()[-1].removeprefix("RESULT ")
            complete &= record(label, json.loads(summary), code)
        common.write_json(REPORT / f"{name}.json", results(state, sample))
    if not complete:
        raise SystemExit("Review incomplete. See stage counts in the report.")


def usage():
    entries = common.read_jsonl(ROOT / "usage.jsonl")
    total = {k: sum(r.get(k) or 0 for r in entries) for k in ("input", "output", "cached", "reasoning")}
    common.write_json(REPORT / "usage.json", {"responses": len(entries), **total})
    print(len(entries), "responses", total)


if __name__ == "__main__":
    stage = sys.argv[1]
    if stage in ("screen", "review"):
        if not api.configured():
            raise SystemExit("Missing review configuration")
        os.environ["BP_USAGE_FILE"] = str(ROOT / "usage.jsonl")
        with (ROOT / "private.log").open("a") as log, redirect_stderr(log), redirect_stdout(log):
            {"screen": screen, "review": review}[stage]()
    else:
        {"discover": discover, "prepare": prepare, "usage": usage}[stage]()
