"""One-time profile migration. Keep partial results outside published state."""
import argparse
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from bp import common
from bp.judge import api, packets, queue, runner, schema, store

WORK = common.DATA / "bootstrap"
PART = WORK / "pending.jsonl"
MARKER = WORK / "profile-3.json"


def review(bench, cache, version, system, stop):
    if stop.is_set():
        return None
    packet = packets.build(bench, cache)
    if not packet["readable"] or not any(packet["chars"].get(k) for k in
                                         ("paper", "abstract", "readme", "page", "card")):
        row = packets.unreadable_row(packet, "api", version)
        row["why_not"] = "Could not retrieve enough source material for review. Retry later."
        return row
    if stop.is_set():
        return None
    try:
        reply = api.complete(system, runner.profile_message(packet), timeout=240, waits=[10, 30])
    except api.Unavailable:
        stop.set()
        raise
    answer = store.parse_json(reply, dict)
    clean, problems = schema.validate_profile(answer, packet["text"], bench["id"])
    if clean is None:
        raise ValueError("invalid profile")
    return store.stamp("profile", clean, "api", api.model_name(), version, packet)


def progress(rows, total):
    counts = {k: sum(r["include"] == k for r in rows.values()) for k in ("yes", "no", "unreadable")}
    return dict(total=total, pending=total-len(rows), **counts,
                papers=sum(bool(r["read"].get("paper")) for r in rows.values()),
                truncated=sum(bool(r["read"].get("cut")) for r in rows.values()))


def checkpoint(rows, total):
    common.write_jsonl(PART, list(rows.values()))
    print(progress(rows, total), flush=True)
    subprocess.run(["git", "add", "--", str(PART)], check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 1:
        subprocess.run(["git", "commit", "-m", f"Profile migration {len(rows)}/{total}", "--", str(PART)], check=True)
        subprocess.run(["git", "push", "origin", "HEAD:main"], check=True)


def migrate(target, rows, version, system, save, seconds, workers=12):
    cache = packets.Cache(packets.CACHE)
    deadline = time.monotonic() + seconds
    stop = threading.Event()
    with ThreadPoolExecutor(workers) as pool:
        for attempt in range(3):
            missing = [b for i, b in target.items() if i not in rows]
            if not missing:
                return
            for offset in range(0, len(missing), 300):
                if time.monotonic() >= deadline:
                    return
                def run(item):
                    if time.monotonic() < deadline:
                        return review(item, cache, version, system, stop)
                jobs = {pool.submit(run, b): b["id"] for b in missing[offset:offset+300]}
                before = len(rows)
                for job in as_completed(jobs):
                    try:
                        row = job.result()
                    except Exception as error:
                        print("Retry needed", jobs[job], type(error).__name__, flush=True)
                        continue
                    if row:
                        rows[jobs[job]] = row
                        if len(rows) % 25 == 0:
                            print(progress(rows, len(target)), flush=True)
                save(rows, len(target))
                if stop.is_set():
                    raise RuntimeError("Model unavailable. Check provider and credentials before resuming.")
                if len(rows) == before and len(jobs) >= 100:
                    raise RuntimeError("No progress on a full batch")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--promote", action="store_true")
    args = parser.parse_args()
    version, system = queue.prompt("profile")
    if version != MARKER.stem:
        raise RuntimeError("Wrong migration version")
    target = common.by_id(queue.benchmarks(common.STATE))
    if not target:
        raise RuntimeError("Empty catalogue")
    rows = {r["id"]: r for r in common.read_jsonl(PART)
            if r["id"] in target and r["judged_by"]["prompt"] == version
            and r["include"] in ("yes", "no", "unreadable")}
    if not args.promote and len(rows) < len(target):
        if not api.configured():
            raise RuntimeError("Missing model credentials")
        migrate(target, rows, version, system, checkpoint, 12600)
    report = progress(rows, len(target))
    print(report)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
            print("### Profile migration\n", report, file=summary)
    if args.promote:
        if report["pending"] or not report["yes"]:
            raise RuntimeError("Incomplete migration. Resume before publishing.")
        path = common.STATE / "profiles.jsonl"
        previous = common.by_id(common.read_jsonl(path))
        common.write_jsonl(path, list({**previous, **rows}.values()))
        common.write_json(MARKER, report)
        PART.unlink()


if __name__ == "__main__":
    main()
