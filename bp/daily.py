"""The daily run: every stage in the order of docs/design.md, each as its own process, then the health check.

    python3 -m bp daily
    python3 -m bp daily --dry-run                 # list the steps
    python3 -m bp daily --from signals            # start at a stage (the run is marked partial)
    python3 -m bp daily --only priority           # one stage, then health (partial)
    python3 -m bp daily --skip-model --profile-limit 50

Each stage's full output goes to data/work/logs/<run>/<stage>.log; its last 25 lines are printed.
Its RESULT line, exit code and seconds go into the run record, data/work/logs/<run>/run.json,
which the health stage appends to data/state/runs.jsonl.

What a failing stage does to the run:
- exit 3 from a judge stage means the model is unavailable: the rest still runs on what is known;
- any other failure in a collect, judge, links, signals or check stage is recorded and the run goes on;
- a failure in resolve, link, priority or export stops the run (health still runs and reports it).
Resolve runs three times: before the screen, after it, and after `links` so the links found there
are in benchmarks.jsonl before signals and profiles read it.
The exit code is health's: 1 when it found an error, or when the run stopped.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import common, resolve
from .judge import queue, verify

TAIL = 25
STOPPING = {"resolve", "resolve2", "resolve3", "link", "priority", "export"}
MODEL = {"screen", "profile", "verify", "read-reports", "review-scores"}


def catalogue_steps(state_dir):
    """Use the same discovery and source recovery in daily and migration workspaces."""
    state = ["--state-dir", str(state_dir)]
    candidates = str(resolve.candidate_file(state_dir))
    return [
        ("resolve", ["bp.resolve", *state]),
        ("screen", ["bp.judge", "run", "--task", "screen", *state, "--candidates", candidates]),
        ("resolve2", ["bp.resolve", *state]),
        ("links", ["bp.links", *state]),
        ("resolve3", ["bp.resolve", *state]),
    ]


def steps(args) -> list[tuple[str, list[str]]]:
    """(label, module and arguments). `--state-dir`/`--out-dir` go only to the stages built to take them."""
    state = ["--state-dir", str(args.state_dir)]
    scope = ["--ids-file", str(args.ids_file)] if args.ids_file else []
    out = ["--out-dir", str(args.out_dir)]
    return [
        ("collect-radar", ["bp.collect.radar", *state]),
        ("collect-sources", ["bp.collect.sources"]),
        ("collect-adapter", ["bp.collect.adapter", *state]),
        ("collect-harbor", ["bp.collect.harbor", *state]),
        ("collect-boards", ["bp.collect.boards", *state]),
        ("collect-reports", ["bp.collect.reports", "--discover", *state]),
        ("read-reports", ["bp.judge.release", "--apply", "--charts", "--limit", str(args.report_limit), *state]),
        *catalogue_steps(args.state_dir),
        ("signals", ["bp.signals", *state]),
        ("profile", ["bp.judge", "run", "--task", "profile", "--limit", str(args.profile_limit), "--workers", "10", *state, *scope]),
        ("link", ["bp.link", "--state", str(args.state_dir), *(["--scan-limit", "0"] if scope else [])]),
        ("collect-evidence", ["bp.collect.evidence", *state, *scope]),
        ("review-scores", ["bp.judge.scores", "--apply", "--workers", "4", "--limit", str(args.score_limit), *state, *scope]),
        ("verify", ["bp.judge.verify", "--apply", "--limit", str(args.verify_limit), *state, *scope]),
        ("priority", ["bp.priority", *state]),
        ("export", ["bp.export", *state, *out]),
        ("check", ["bp.check", *state, *(["--sample-out", str(args.out_dir)] if scope else [])]),
        ("health", ["bp.health", *state, *out]),
    ]


def parse_result(lines: list[str]) -> dict | None:
    for line in reversed(lines):
        if line.startswith("RESULT "):
            try:
                result = json.loads(line[7:])
                return result if isinstance(result, dict) else None
            except ValueError:
                return None
    return None


def run_stage(label: str, cmd: list[str], log: Path) -> dict:
    started = time.time()
    tail: collections.deque[str] = collections.deque(maxlen=TAIL)
    result_lines: list[str] = []
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    with log.open("w") as fh:
        try:
            proc = subprocess.Popen([sys.executable, "-u", "-m", *cmd], cwd=common.ROOT, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, errors="replace", env=env)
        except OSError as err:
            fh.write(f"could not start: {err}\n")
            return {"stage": label, "exit": 127, "seconds": 0, "result": None, "tail": str(err)[:400]}
        for line in proc.stdout:
            fh.write(line)
            line = line.rstrip("\n")
            tail.append(line)
            if line.startswith("RESULT "):
                result_lines.append(line)
        code = proc.wait()
    common.say(f"---- {label}: last {min(TAIL, len(tail))} lines (full log {log.relative_to(common.ROOT) if log.is_relative_to(common.ROOT) else log})")
    for line in tail:
        common.say("  | " + line)
    row = {"stage": label, "exit": code, "seconds": round(time.time() - started, 1), "result": parse_result(result_lines)}
    if code != 0 and label in MODEL:
        row["tail"] = "\n".join(list(tail)[-8:])[-1500:]      # lets health name the reason (e.g. no credit)
    return row


def model_totals(stages: list[dict]) -> dict:
    calls = refused = 0
    for s in stages:
        if s["stage"] in MODEL and s.get("result"):
            r = s["result"]
            calls += int(r.get("calls", r.get("attempted", 0)) or 0)
            refused += int(r.get("refused", 0) or 0)
    return {"calls": calls, "refused": refused}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bp daily", description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="list the steps and stop")
    parser.add_argument("--from", dest="start", metavar="STAGE", help="start at this stage")
    parser.add_argument("--only", metavar="STAGE", help="run only this stage (and health)")
    parser.add_argument("--profile-limit", type=int, default=0, help="profile budget, 0 uses the daily schedule")
    parser.add_argument("--verify-limit", type=int, default=verify.DAILY_LIMIT, help="research reviews per run (0 disables)")
    parser.add_argument("--report-limit", type=int, default=2, help="AI report calls per run (0 disables)")
    parser.add_argument("--score-limit", type=int, default=10, help="external score review batches per run (0 disables)")
    parser.add_argument("--skip-model", action="store_true", help="skip all model stages")
    parser.add_argument("--ids-file", type=Path, help="resume at profile for these IDs, skip unrelated scans and model calls")
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--out-dir", type=Path, default=common.WEB_DATA)
    parser.add_argument("--logs", type=Path, default=common.WORK / "logs")
    args = parser.parse_args(argv)
    if args.ids_file:
        if not args.ids_file.is_file() or args.start or args.only:
            parser.error("--ids-file requires a readable file and runs from profile")
        requested = set(queue.read_ids(None, args.ids_file))
        known = common.by_id(common.read_jsonl(args.state_dir / "benchmarks.jsonl"))
        if not requested or requested - known.keys():
            parser.error(f"Expected benchmark IDs from this catalogue. Unknown IDs: {sorted(requested - known.keys())}")
        args.start = "profile"
        args.report_limit = 0

    plan = steps(args)
    labels = [label for label, _ in plan]
    for name in (args.start, args.only):
        if name and name not in labels:
            parser.error(f"unknown stage {name!r}; one of: {', '.join(labels)}")
    selected = set(labels)
    if args.start:
        selected = set(labels[labels.index(args.start):])
    if args.only:
        selected = {args.only}
    selected.add("health")
    if args.skip_model:
        selected -= MODEL
    if args.verify_limit <= 0:
        selected.discard("verify")
    if args.score_limit <= 0:
        selected.discard("collect-evidence")
        selected.discard("review-scores")
    if args.report_limit <= 0:
        selected.discard("read-reports")

    if args.state_dir.resolve() != common.STATE.resolve() and "collect-sources" in selected:
        parser.error("Discovery uses checkout-wide files. Run it in a separate checkout or start after resolution.")

    if args.dry_run:
        for i, (label, cmd) in enumerate(plan, 1):
            mark = "run " if label in selected else "skip"
            common.say(f"{i:2}. [{mark}] {label:16} python3 -m {' '.join(cmd)}")
        common.say("RESULT " + json.dumps({"attempted": 0, "ok": 0, "failed": 0, "steps": len(plan), "selected": len(selected)}))
        return 0

    run_id = common.now().replace(":", "")
    logs = args.logs / run_id
    record = {"run": run_id, "started": common.now(), "partial": bool(args.start or args.only),
              "options": {"sample": bool(args.ids_file), "from": args.start, "only": args.only, "skip_model": args.skip_model, "profile_limit": args.profile_limit,
                          "report_limit": args.report_limit, "score_limit": args.score_limit,
                          "verify_limit": args.verify_limit},
              "stopped": None, "stages": []}
    record_path = logs / "run.json"
    for label, cmd in plan:
        if label == "health":
            break
        if label not in selected:
            if args.skip_model and label in MODEL:
                record["stages"].append({"stage": label, "skipped": "skip-model"})
            continue
        if record["stopped"]:
            record["stages"].append({"stage": label, "skipped": f"run stopped at {record['stopped']}"})
            continue
        if label in ("collect-evidence", "review-scores", "verify") and common.daily_deadline_reached():
            record["stages"].append({"stage": label, "skipped": "deadline"})
            continue
        row = run_stage(label, cmd, logs / f"{label}.log")
        record["stages"].append(row)
        code = row["exit"]
        result = row["result"] or {}
        verdict = "ok" if result else "missing result"
        problems = ("failed", "source_errors", "feed_errors", "scan_errors", "incomplete", "rejected")
        if any(result.get(k) for k in problems) or (result.get("papers") or {}).get("incomplete"):
            verdict = "partial"
        if code != 0:
            if label in MODEL and code == 3:
                verdict = "model unavailable; continuing"
            elif label in STOPPING:
                record["stopped"] = label
                verdict = "STOP"
            else:
                verdict = "failed; continuing"
        common.say(f"==== {label}: exit {code} in {row['seconds']}s, {verdict}; RESULT {json.dumps(row['result'])[:300]}")
        if label == "profile" and code == 0 and not args.ids_file and not args.profile_limit and (row["result"] or {}).get("deferred") and os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write("resume=true\n")

    record["ended"] = common.now()
    record["model"] = model_totals(record["stages"])
    common.write_json(record_path, record)
    health_cmd = dict(plan)["health"] + ["--record", str(record_path)]
    row = run_stage("health", health_cmd, logs / "health.log")
    if row["exit"] == 0 and (row["result"] or {}).get("publishable") and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write("exported=true\n")
    common.say(f"==== health: exit {row['exit']}")
    ran = [s for s in record["stages"] if not s.get("skipped")]
    result = {"attempted": len(ran), "ok": sum(1 for s in ran if s["exit"] == 0), "failed": sum(1 for s in ran if s["exit"] != 0),
              "stopped": record["stopped"], "health": row["exit"], "run": run_id,
              "seconds": round(sum(s.get("seconds") or 0 for s in ran) + row["seconds"], 1)}
    common.say("RESULT " + json.dumps(result))
    return 1 if (row["exit"] != 0 or record["stopped"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
