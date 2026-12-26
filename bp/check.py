"""The check set: cases with known answers, tested against the current state.

Reads  tests/checkset.json, data/state/*, data/ids.json
Prints one line per case: PASS, FAIL (expected, got) or SKIP (the state it needs does not exist yet).

    python3 -m bp check
    python3 -m bp check --stage resolve
    python3 -m bp check --state-dir tests/fixtures/state

Exit 1 when any case fails or the full check set has no passing case.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import common
from . import priority as prio

CHECKSET = common.ROOT / "tests" / "checkset.json"


class Skip(Exception):
    """The state this case needs is not there yet."""


def dotted(obj, path: str):
    for part in path.split("."):
        if not isinstance(obj, dict) or part not in obj:
            raise KeyError(path)
        obj = obj[part]
    return obj


def matches(expected, got) -> bool:
    if isinstance(expected, list) and not isinstance(got, list):
        return got in expected
    return expected == got


class State:
    def __init__(self, state: Path):
        self.dir = state
        self.benchmarks = common.read_jsonl(state / "benchmarks.jsonl")
        self.by_id = common.by_id(self.benchmarks)
        ids = common.read_json(state.parent / "ids.json", {}) or {}
        self.merged = ids.get("merged") or {}
        self.by_key = ids.get("by_key") or {}
        self.index = prio.name_index(self.benchmarks)
        self.profiles = common.by_id(common.read_jsonl(state / "profiles.jsonl")) if (state / "profiles.jsonl").exists() else None
        self.harbor = common.by_id(common.read_jsonl(state / "harbor_status.jsonl")) if (state / "harbor_status.jsonl").exists() else None
        self.priority = common.by_id(common.read_jsonl(state / "priority.jsonl")) if (state / "priority.jsonl").exists() else None
        self.adapter = common.read_json(state / "adapter.json")

    def final(self, bid: str | None) -> str | None:
        seen = set()
        while bid in self.merged and bid not in seen:
            seen.add(bid)
            bid = self.merged[bid]
        return bid

    def find(self, name: str) -> str | None:
        key = common.norm(name)
        bid = self.index.get(key) or self.by_key.get(key)
        bid = self.final(bid)
        return bid if bid in self.by_id else None


def evaluate(case: dict, s: State) -> tuple[str, str]:
    """(PASS|FAIL|SKIP, detail)."""
    if not s.benchmarks:
        raise Skip("no benchmarks.jsonl")
    expect = case.get("expect") or {}
    bid = s.find(case["benchmark"]) if case.get("benchmark") else None
    bench = s.by_id.get(bid) if bid else None
    problems = []
    for key, want in expect.items():
        if key == "exists":
            got = bench is not None
        elif key == "parent_name":
            if bench is None:
                problems.append(f"parent_name: expected {want!r}, got no benchmark named {case['benchmark']!r}")
                continue
            parent = s.by_id.get(bench.get("parent")) if bench.get("parent") else None
            got = parent.get("name") if parent else None
            if want is not None and parent is not None and s.find(want) == parent["id"]:
                got = want                      # the parent is that benchmark, under whichever spelling
        elif key == "relation":
            if bench is None:
                problems.append(f"relation: expected {want!r}, got no benchmark")
                continue
            got = bench.get("relation")
        elif key == "same_as":
            other = s.find(want)
            if bench is None or other is None:
                problems.append(f"same_as: expected {case['benchmark']!r} and {want!r} to be one benchmark, "
                                f"got {bid or 'nothing'} and {other or 'nothing'}")
                continue
            got = want if other == bid else f"{want} is {other}, {case['benchmark']} is {bid}"
        elif key == "harbor_status":
            if s.harbor is None:
                raise Skip("no harbor_status.jsonl")
            if bench is None:
                problems.append(f"harbor_status: expected {want!r}, got no benchmark named {case['benchmark']!r}")
                continue
            if bid not in s.harbor:
                raise Skip(f"no harbor status for {bid}")
            got = s.harbor[bid].get("status")
        elif key == "harbor_packaged_by":
            if s.harbor is None or bench is None or bid not in s.harbor:
                raise Skip("no harbor status for this benchmark")
            got = s.harbor[bid].get("packaged_by")
        elif key == "adapter_rows_linked_min_share":
            if s.harbor is None or not s.adapter:
                raise Skip("no harbor_status.jsonl or adapter.json")
            rows = [(r.get("sheet"), r.get("row")) for r in s.adapter.get("rows") or [] if (r.get("name") or "").strip()]
            linked = {(r.get("sheet"), r.get("row")) for h in s.harbor.values()
                      for r in (h.get("adapter_rows") or ([h["adapter_row"]] if h.get("adapter_row") else []))}
            share = sum(1 for r in rows if r in linked) / len(rows) if rows else 0.0
            if share < want:
                problems.append(f"{key}: expected at least {want}, got {share:.3f} ({sum(1 for r in rows if r in linked)} of {len(rows)})")
            continue
        elif key == "critical_or_high_not_in_adapter_list_min":
            if s.priority is None or s.harbor is None:
                raise Skip("no priority.jsonl or harbor_status.jsonl")
            in_list = set()
            for h in s.harbor.values():
                if (h.get("adapter_row") or {}).get("sheet") is not None:
                    in_list.add(prio.top_of(h["id"], s.by_id))
            got_n = sum(1 for i, r in s.priority.items() if r.get("level") in ("critical", "high")
                        and i not in in_list and not r.get("done"))
            if got_n < want:
                problems.append(f"{key}: expected at least {want}, got {got_n}")
            continue
        else:                                   # include, or a dotted path into the profile
            if s.profiles is None:
                raise Skip("no profiles.jsonl")
            if bench is None:
                problems.append(f"{key}: expected {want!r}, got no benchmark named {case['benchmark']!r}")
                continue
            prof = s.profiles.get(bid)
            if prof is None:
                raise Skip(f"no profile for {bid}")
            try:
                got = dotted(prof, key)
            except KeyError:
                problems.append(f"{key}: expected {want!r}, got nothing")
                continue
        if not matches(want, got):
            problems.append(f"{key}: expected {want!r}, got {got!r}")
    return ("FAIL", "; ".join(problems)) if problems else ("PASS", "")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bp check", description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--checkset", type=Path, default=CHECKSET)
    parser.add_argument("--stage", help="only the cases for this stage (resolve, link, profile, priority, ...)")
    parser.add_argument("--sample-out", type=Path, help="check a sample export against its state instead of pool-wide expectations")
    args = parser.parse_args(argv)
    if args.sample_out:
        from . import site_check

        stats = site_check.validate(args.sample_out, args.state_dir)
        common.say("RESULT " + json.dumps({"attempted": 1, "ok": 1, "failed": 0, **stats}))
        return 0
    cases = (common.read_json(args.checkset, {}) or {}).get("cases") or []
    if args.stage:
        cases = [c for c in cases if c.get("stage") == args.stage]
    s = State(args.state_dir)
    counts = {"attempted": 0, "ok": 0, "failed": 0, "skipped": 0}
    failed_cases = []
    for case in cases:
        counts["attempted"] += 1
        try:
            verdict, detail = evaluate(case, s)
        except Skip as why:
            verdict, detail = "SKIP", str(why)
        label = f"{case['id']} [{case.get('stage')}]"
        if verdict == "PASS":
            counts["ok"] += 1
            common.say(f"PASS {label}")
        elif verdict == "SKIP":
            counts["skipped"] += 1
            common.say(f"SKIP {label}: {detail}")
        else:
            counts["failed"] += 1
            failed_cases.append(case["id"])
            common.say(f"FAIL {label}: {detail}")
    common.say("RESULT " + json.dumps({**counts, "failed_cases": failed_cases}))
    return 1 if counts["failed"] or (not args.stage and not counts["ok"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
