"""Answer local profile batches with the Codex command-line tool instead of Claude subagents.

    python3 -m bp.judge.codex_run --from 343 --to 420 --workers 6
    python3 -m bp.judge.codex_run --all --workers 6

Each batch laid out by `bp.judge.split` (data/work/judge/read/<batch>/) is given to one `codex exec`
run, which reads the text files and writes data/work/judge/profile/<batch>.out.json. Batches that
already have an answer file are skipped, so a stopped run can simply be started again.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import subprocess
import time
from pathlib import Path

from bp import common

ROOT = common.WORK / "judge"

PROMPT = """You are a careful reader filling in fact records about AI benchmarks. Work only with the files named here; do not browse the web and do not use what you remember about any benchmark.

Folder: {root}/read/{batch}/
1. Read instructions.md completely and follow it exactly. Read answer_shape.json (the example record, the allowed values and the length limits).
2. Read items.json: it lists each benchmark's id, name, text file, and how many lines the file has.
3. For each benchmark, read its WHOLE text file (lines are at most 400 characters; page through long files). Do not skim or stop early; facts such as where the tasks are released, how answers are checked and whether reference solutions exist are often in one clause deep in the paper, in the README, in the file list or in the dataset card near the end of the file.
4. Write that benchmark's record before moving to the next one, so nothing is mixed up between benchmarks.

Rules that matter most:
- Every fact needs a quote copied character for character from that benchmark's text file. A program checks each quote and throws away facts whose quote it cannot find. Line breaks inside a quote do not matter.
- "not_stated" must be true: before writing it for tasks, verifier, origin or oracle, search the text once more for that fact (for example grep the file for words like release, available, huggingface, github, dataset, test, judge, rubric, solution, oracle, gold, annot). A line of the file list or dataset card that shows the thing exists is valid evidence.
- Be loose on include: look for a highlight, do not hunt for flaws.

Output: write {root}/profile/{batch}.out.json containing exactly
{{"model": "{model}", "results": [ one record per benchmark ]}}
with every id copied exactly from items.json. Then check it parses as JSON and that it has one record per id. Do not write or change any other file."""


def run(batch: str, model: str, effort: str, timeout: int) -> tuple[str, str]:
    out = ROOT / "profile" / f"{batch}.out.json"
    if out.exists():
        return batch, "already answered"
    if not (ROOT / "read" / batch / "items.json").exists():
        return batch, "not laid out (run bp.judge.split)"
    log = ROOT / "codex-logs"
    log.mkdir(parents=True, exist_ok=True)
    cmd = ["codex", "exec", "-m", model, "-c", f'model_reasoning_effort="{effort}"', "-s", "workspace-write",
           "-C", str(ROOT), "--skip-git-repo-check", "--ephemeral", "-o", str(log / f"{batch}.last.txt"),
           PROMPT.format(root=ROOT, batch=batch, model=model)]
    started = time.time()
    try:
        with open(log / f"{batch}.log", "w") as fh:
            done = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        return batch, f"timed out after {timeout}s"
    took = int(time.time() - started)
    if not out.exists():
        return batch, f"no answer file (exit {done.returncode}, {took}s); see codex-logs/{batch}.log"
    try:
        n = len(json.loads(out.read_text())["results"])
    except (ValueError, KeyError, TypeError) as err:
        return batch, f"answer file unreadable: {err}"
    return batch, f"ok, {n} records, {took}s"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bp.judge.codex_run", description=__doc__.splitlines()[0])
    ap.add_argument("--from", dest="first", type=int)
    ap.add_argument("--to", dest="last", type=int)
    ap.add_argument("--all", action="store_true", help="every laid-out batch without an answer")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--model", default="gpt-6.2-sol")
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--timeout", type=int, default=2400)
    args = ap.parse_args(argv)
    if args.all:
        batches = sorted(p.name for p in (ROOT / "read").glob("batch-*") if (ROOT / "profile" / f"{p.name}.json").exists())
    else:
        batches = [f"batch-{n:03d}" for n in range(args.first, args.last + 1)]
    counts = {"attempted": len(batches), "ok": 0, "failed": 0, "skipped": 0}
    with cf.ThreadPoolExecutor(max_workers=args.workers) as pool:
        for batch, note in pool.map(lambda b: run(b, args.model, args.effort, args.timeout), batches):
            common.say(f"{batch}: {note}")
            counts["ok" if note.startswith("ok") else "skipped" if note.startswith("already") else "failed"] += 1
    common.say("RESULT " + json.dumps(counts))
    return 0 if not counts["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
