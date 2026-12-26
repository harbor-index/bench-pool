"""Measure score and edition evidence for one fixed sample."""
import json
import os
import sys
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common, priority
from bp.judge import queue, scores, series, verify

root = Path(os.environ["RUNNER_TEMP"])
trial = root / "trial"
sample = trial / "fresh"
state = sample / "state"
ids = sample / "sample.ids"


def inputs():
    selected = set(queue.read_ids(None, ids))
    st = priority.load(state)
    assert len(selected) == 24 and selected == set(st["profiles"])
    assert not st["reviews"]
    assert all(queue.reviewed(p) for p in st["profiles"].values())
    today = common.today()
    ment = priority.mentions(st, today)
    pending = scores.pending_batches(st, {k: v for k, v in ment.items() if k in selected}, today)
    priority.prepare_scores(st, ment, today)
    pairs = list(series.comparisons(st, selected))
    print(json.dumps(dict(profiles=len(selected), groups=len(pairs), batches=len(pending),
                          scores=sum(len(rows) for _, rows in pending))), flush=True)
    assert all(t["id"] in selected for t, _ in pending) and len(pending) <= 110
    assert all(set(job["members"]) <= selected for job, _ in pairs)
    return pending, [job for job, saved in pairs if saved is None]


def compare():
    pending, jobs = inputs()
    reader = verify.Reader("verify", verify.SYSTEM, state=state, backfill=True)
    results = []
    with ThreadPoolExecutor(3) as pool:
        for items in reader.passes(jobs):
            results.extend(r for r in pool.map(lambda j: verify.assess(j, None, reader), items) if r)
    common.write_jsonl(state / "series.jsonl", results)
    print("families", len(results), "of", len(jobs))
    return int(bool(pending) or len(results) != len(jobs))


def main(step):
    if step == "prepare":
        with tarfile.open(root / "fixed.tar.gz") as tar:
            tar.extractall(trial, filter="data")
        inputs()
    elif step == "scores":
        return scores.main(["--state-dir", str(state), "--ids-file", str(ids), "--workers", "4",
                            "--limit", "110", "--apply", "--backfill"])
    elif step == "compare":
        return compare()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
