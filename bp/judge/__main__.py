"""The judge: `screen` (is this record a benchmark?) and `profile` (read it, decide include, record release facts).

    python3 -m bp.judge run    --task screen|profile [--limit N] [--backend api]
    python3 -m bp.judge export --task profile --limit N [--batch 8] [--ids-file F]
    python3 -m bp.judge ingest --task profile
    python3 -m bp.judge status --task profile [--backfill]

Every command takes --state-dir (default data/state), --work-dir (default data/work/judge),
--cache-dir (default data/raw/pages2) and --candidates (default data/work/candidates.jsonl).
The last line printed is `RESULT {...}`. Exit codes: 0 done, 1 nothing could be done, 3 the
model endpoint refused (no credit or key rejected) or is not configured.
"""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

from bp import common
from bp.judge import local, packets, queue, runner


def _args(argv):
    ap = argparse.ArgumentParser(prog="python3 -m bp.judge", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("run", "export", "ingest", "status"):
        p = sub.add_parser(name)
        p.add_argument("--task", choices=queue.TASKS, required=name != "status")
        p.add_argument("--state-dir", type=Path, default=common.STATE)
        p.add_argument("--work-dir", type=Path, default=local.WORK)
        p.add_argument("--cache-dir", type=Path, default=packets.CACHE)
        p.add_argument("--candidates", type=Path, default=common.WORK / "candidates.jsonl")
        if name in ("run", "status"):
            p.add_argument("--backfill", action="store_true",
                           help="review superseded candidates and new editions only")
        if name in ("run", "export"):
            p.add_argument("--limit", type=int, default=None)
            p.add_argument("--ids", default=None, help="ids to take first, comma or space separated")
            p.add_argument("--ids-file", default=None, help="restrict work to these IDs")
            p.add_argument("--force", action="store_true", help="judge the named ids again even if not due")
        if name == "run":
            p.add_argument("--backend", choices=("api",), default="api")
            p.add_argument("--workers", type=int, default=None)
            p.add_argument("--finalize-backfill", action="store_true",
                           help="replace obsolete readings from current sources in the isolated backfill workspace")
        if name == "export":
            p.add_argument("--batch", type=int, default=None, help="items per batch file (default: screen 20, profile 8)")
    args = ap.parse_args(argv)
    if getattr(args, "backfill", False) and args.task != "profile":
        ap.error("--backfill requires --task profile")
    if getattr(args, "finalize_backfill", False) and (not args.backfill or args.state_dir.resolve() == common.STATE.resolve()):
        ap.error("--finalize-backfill requires --backfill and a separate state directory")
    return args


def status(args) -> dict:
    out = {}
    cache = packets.Cache(args.cache_dir, offline=True)
    for task in ([args.task] if args.task else queue.TASKS):
        version, _ = queue.prompt(task)
        rows = common.read_jsonl(Path(args.state_dir) / queue.STATE_FILE[task])
        if task == "screen":
            due = queue.screen_due(args.candidates, args.state_dir)
            reasons = collections.Counter({"new": len(due)})
        else:
            due = queue.profile_due(args.state_dir, cache, version, backfill=args.backfill)
            reasons = collections.Counter(r for _, r in due)
        by = collections.Counter("{backend} / {model} / {prompt}".format(**{k: (r.get("judged_by") or {}).get(k) for k in ("backend", "model", "prompt")})
                                 for r in rows)
        answers = collections.Counter(str(r.get("include")) if task == "profile" else ("benchmark" if r.get("bench") else "not a benchmark")
                                      for r in rows)
        waiting = local.batch_files(args.work_dir, task)
        answered = [p for p in waiting if p.with_name(p.name.replace(".json", ".out.json")).exists()]
        common.say(f"{task} (prompt {version}): {len(due)} due ({', '.join(f'{k} {v}' for k, v in reasons.items()) or 'none'}), "
                   f"{len(rows)} done ({', '.join(f'{k} {v}' for k, v in answers.items()) or 'none'})")
        for key, n in by.most_common():
            common.say(f"  judged by {key}: {n}")
        common.say(f"  batch files waiting: {len(waiting)}, of which answered and ready to ingest: {len(answered)}")
        out[task] = {"due": len(due), "done": len(rows), "batches_waiting": len(waiting), "batches_answered": len(answered)}
    return out


def main(argv=None) -> int:
    args = _args(argv)
    common.load_env()
    if args.command == "status":
        result = status(args)
        common.say("RESULT " + json.dumps(result))
        return 0
    cache = packets.Cache(args.cache_dir)
    ids = queue.read_ids(getattr(args, "ids", None), getattr(args, "ids_file", None))
    if args.command == "run":
        if args.task == "screen":
            counts, code = runner.run_screen(args.state_dir, args.candidates, args.limit, ids, args.force,
                                             args.workers or 2, restricted=bool(args.ids_file))
        else:
            if args.backfill and (args.ids_file or args.ids is not None) and not ids:
                raise SystemExit("Empty backfill selection")
            counts, code = runner.run_profile(args.state_dir, cache, args.limit, ids, args.force, args.workers or 3,
                                              backfill=args.backfill, finalize_backfill=args.finalize_backfill,
                                              restricted=bool(args.ids_file))
    elif args.command == "export":
        counts, code = local.export(args.task, args.state_dir, args.work_dir, cache, args.candidates,
                                    args.limit, args.batch, ids, args.force, restricted=bool(args.ids_file))
    else:
        counts, code = local.ingest(args.task, args.state_dir, args.work_dir)
    result = {"task": args.task, "command": args.command, **{k: v for k, v in counts.items() if not k.startswith("_")}}
    common.say("RESULT " + json.dumps(result))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
