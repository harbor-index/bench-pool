"""Isolated repeatability check against archived source materials."""
import gzip
import json
import os
import shutil
import tarfile
from pathlib import Path

from bp.judge import api, verify


def run(root):
    folder = root / "inputs"
    with tarfile.open(root / "fixed.tar.gz") as data:
        data.extractall(folder, filter="data")
    expected = json.loads((folder / "requests.json").read_text())
    if not api.configured() or len(expected) != 9:
        raise SystemExit("Check trial configuration")
    for i in range(1, 4):
        base = root / "trial" / f"round-{i}"
        state = base / "state"
        shutil.copytree(folder / "state", state)
        shutil.copyfile(folder / "task-scopes.json", base / "task-scopes.json")
        os.environ["BP_USAGE_FILE"] = str(base / "usage.jsonl")
        code = verify.main(["--state-dir", str(state), "--workers", "2", "--limit", "9", "--apply", "--backfill"])
        if code:
            raise SystemExit(code)
        seen = {}
        for stage in ("series", "verify"):
            with gzip.open(state / "reviews" / (stage + ".jsonl.gz"), "rt") as stream:
                for row in map(json.loads, stream):
                    seen[stage + " " + row["benchmark"]] = row["request_id"]
        if seen != expected:
            raise SystemExit("Unexpected input")
        print("Round", i, "completed with identical inputs", flush=True)


if __name__ == "__main__":
    run(Path(os.environ["RUNNER_TEMP"]))
