"""Evaluate a bounded sample with the same input documents, independent of daily."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tarfile

from bp import common, export, link, priority, site_check
from bp.judge import api, packets, queue, runner, scores, verify


def record(base, name, result, code):
    report = base / "report/stages.json"
    result = dict(result)
    result["status"] = "incomplete" if code or result.get("remaining") else "done"
    common.write_json(report, {**common.read_json(report, {}), name: result})
    if result["status"] != "done":
        raise SystemExit("Incomplete stage")


def run(root, stage):
    base = root / "trial" / "fresh"
    if stage == "prepare":
        with tarfile.open(root / "fixed.tar.gz") as data:
            data.extractall(base, filter="data")
        (base / "report").mkdir()
    sample = common.read_json(base / "sample.json")
    state = base / "state"
    profiles = common.by_id(common.read_jsonl(state / "profiles.jsonl"))
    if len(sample) != 24 or not profiles.keys() <= sample.keys():
        raise SystemExit("Review scope mismatch")
    ids = base / "sample.ids"
    os.environ["BP_USAGE_FILE"] = str(base / "usage.jsonl")
    cache = packets.Cache(base / "pages", offline=True)
    if stage == "prepare":
        ids.write_text("\n".join(sample))
        expected = common.by_id(common.read_json(base / "packets.json"))
        due = queue.profile_due(state, cache, queue.PROFILE_VERSION, list(sample), restricted=True, backfill=True)
        actual = {b["id"]: packets.build(b, cache)["input"] for b, _ in due}
        if actual != {bid: expected[bid]["input"] for bid in sample}:
            raise SystemExit("Source packet changed")
        return
    if stage != "export" and not api.configured():
        raise SystemExit("Missing model configuration")
    if stage == "profiles":
        result, code = runner.run_profile(state, cache, len(sample), list(sample), False, workers=4,
                                          restricted=True, backfill=True)
        result["remaining"] = len(sample) - result["ok"] - result["fixed"] - result["unreadable"]
        record(base, stage, result, code)
        return
    if set(profiles) != set(sample):
        raise SystemExit("Missing profile")
    if stage in ("scores", "verify"):
        command, limit = (scores.main, 320) if stage == "scores" else (verify.main, 40)
        with redirect_stdout(StringIO()) as log:
            code = command(["--state-dir", str(state), "--ids-file", str(ids), "--workers", "4",
                            "--limit", str(limit), "--apply", "--backfill"])
        print(log.getvalue(), flush=True)
        result = json.loads(log.getvalue().splitlines()[-1].removeprefix("RESULT "))
        record(base, stage, result, code)
        return
    if stage != "export" or link.main(["--state", str(state), "--scan-limit", "0", "--quiet"]):
        raise SystemExit("Adapter linking failed")
    priority.main(["--state-dir", str(state)])
    out = base / "site"
    export.main(["--state-dir", str(state), "--out-dir", str(out)])
    common.write_json(base / "report/export.json", site_check.validate(out, state))
    st = priority.load(state)
    day = common.today()
    evidence = priority.mentions(st, day)
    if scores.pending_batches(st, {bid: m for bid, m in evidence.items() if bid in sample}, day):
        raise SystemExit("Outstanding score batch")
    priority.prepare_scores(st, evidence, day)
    if verify.pending(st, sample):
        raise SystemExit("Outstanding sampling review")


if __name__ == "__main__":
    run(Path(os.environ["RUNNER_TEMP"]), sys.argv[1])
