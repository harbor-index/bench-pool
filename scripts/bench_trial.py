"""Reread eight frozen source packets independently with the research reader."""

import gzip
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp.judge import api, records, store, verify
from bp.judge.reader import Reader


def run(sample, state, number):
    stage = f"reading-{number}"
    reader = Reader(stage, verify.SYSTEM, state=state, waits=(5,))

    def one(item):
        bid, entry = item
        message = entry["request"]
        data = json.loads(message)
        target = {"scope": data["target"], "input": entry["input"],
                  "grading": data["grading"], "best": data["best"]}
        reference = next((p for p in data["peers"] if p["id"] == entry["reference"]), None)
        tags = dict(benchmark=bid, source_input=entry["input"], request_id=records.request_id(verify.SYSTEM, message))

        def parse(text):
            return verify.validate(store.parse_json(text, dict), target, data["peers"], data["sources"], reference)

        try:
            result = reader.ask(f"{stage} {bid}", message, parse, **tags)
        except (api.Unavailable, api.CallError, ValueError) as exc:
            records.record(state, stage + "-checks", **tags, error=str(exc))
            return False
        records.record(state, stage + "-checks", **tags, validated=result, priority=verify.level(result))
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(one, sample.items()))
    print(f"Reading {number}: {sum(results)}/{len(results)} valid", flush=True)
    return all(results)


if __name__ == "__main__":
    root = Path(os.environ["RUNNER_TEMP"])
    with gzip.open(root / "packet.json.gz", "rt") as stream:
        sample = json.load(stream)
    if len(sample) != 8:
        raise SystemExit("Expected eight packets")
    failed = False
    for number in (1, 2, 3):
        if not run(sample, root / "trial", number):
            failed = True
    raise SystemExit(int(failed))
