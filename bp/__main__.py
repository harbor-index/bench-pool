"""python3 -m bp <stage> [args]: run one stage. With no arguments, list the stages.

Each stage's module is imported only when it is asked for, so a module that is missing or broken
only breaks its own command.
"""
from __future__ import annotations

import importlib
import runpy
import sys

# command -> (module, one line about it). Kept static so listing imports nothing.
STAGES = {
    "collect-radar": ("bp.collect.radar", "Benchmark Radar: snapshots, model cards, leaderboards"),
    "collect-boards": ("bp.collect.boards", "public leaderboard results and protocols"),
    "collect-reports": ("bp.collect.reports", "release tables and first-party model announcements"),
    "collect-evidence": ("bp.collect.evidence", "follow published result sources and methods"),
    "collect-sources": ("bp.collect.sources", "our own connectors: arXiv, Hugging Face, GitHub, lab blogs"),
    "collect-adapter": ("bp.collect.adapter", "mirror the team's Adapter List and its pull requests"),
    "collect-harbor": ("bp.collect.harbor", "the Harbor registry and Harbor Hub"),
    "resolve": ("bp.resolve", "merge records into candidates and benchmarks, with stable ids"),
    "links": ("bp.links", "find the paper, repository and dataset of benchmarks that have none"),
    "judge": ("bp.judge", "the model judge: run|export|ingest|status --task screen|profile"),
    "signals": ("bp.signals", "GitHub stars, citations, Hugging Face likes, with weekly history"),
    "link": ("bp.link", "where each benchmark stands with Harbor"),
    "priority": ("bp.priority", "levels and plain reasons, no model call"),
    "export": ("bp.export", "the files the site reads, in web/data/v2/"),
    "check": ("bp.check", "test the state against the check set"),
    "health": ("bp.health", "findings about a run; exit 1 on an error"),
    "plan": ("bp.plan", "inspect pending work from local state without downloading or calling a model"),
    "daily": ("bp.daily", "run every stage in order, then health"),
    "backfill": ("bp.backfill", "review existing candidates in a separate local workspace"),
}


def usage() -> str:
    width = max(map(len, STAGES))
    lines = ["usage: python3 -m bp <stage> [args]   (python3 -m bp <stage> --help for its options)", ""]
    lines += [f"  {name:<{width}}  {about}" for name, (_, about) in STAGES.items()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    name, rest = argv[0], argv[1:]
    if name not in STAGES:
        print(f"unknown stage {name!r}\n\n{usage()}", file=sys.stderr)
        return 2
    module = STAGES[name][0]
    try:
        mod = importlib.import_module(module)
    except ImportError as err:
        print(f"{name}: cannot import {module}: {err}", file=sys.stderr)
        return 2
    if hasattr(mod, "main"):
        return int(mod.main(rest) or 0)
    # A package whose entry point is its __main__ (bp.judge): run it as `python3 -m` would.
    sys.argv = [module, *rest]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
