"""Measure repeatability without reconstructing or changing historical inputs."""
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import shutil
import tarfile

from bp import common
from bp.judge import api, verify
from bp.judge.reader import Reader


def run(root):
    folder = root / "inputs"
    with tarfile.open(root / "fixed.tar.gz") as data:
        data.extractall(folder, filter="data")
    config = common.read_json(folder / "inputs.json")
    if len(config["jobs"]) != 9 or not api.configured():
        raise SystemExit("Check frozen workload")
    for i in range(1, 4):
        base = root / "trial" / f"round-{i}"
        state = base / "state"
        shutil.copytree(folder / "state", state)
        os.environ["BP_USAGE_FILE"] = str(base / "usage.jsonl")
        reader = Reader("verify", verify.SYSTEM, state=state, backfill=True)
        ratings, comparisons = [], []
        with ThreadPoolExecutor(2) as pool:
            for group in reader.passes(config["jobs"]):
                for result in pool.map(lambda b: verify.assess(b, config["state"], reader), group):
                    if result:
                        (comparisons if "editions" in result else ratings).append(result)
        common.write_jsonl(state / "verification.jsonl", ratings)
        common.write_jsonl(state / "series.jsonl", comparisons)
        if len(ratings) != 8 or len(comparisons) != 1:
            raise SystemExit("Incomplete readings")
        seen = {}
        for stage in ("series", "verify"):
            with gzip.open(state / "reviews" / (stage + ".jsonl.gz"), "rt") as stream:
                for row in map(json.loads, stream):
                    seen[stage + " " + row["benchmark"]] = row["request_id"]
        if seen != config["requests"]:
            raise SystemExit("Unexpected input")
        print("Round", i, "completed with identical inputs", flush=True)


if __name__ == "__main__":
    run(Path(os.environ["RUNNER_TEMP"]))
