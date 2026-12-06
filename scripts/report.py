#!/usr/bin/env python3
"""Write the day's report: what is new, what was recommended, what changed tier.

Reads  web/data/benchmarks.json and web/data/v1/changes/   (run scripts/build.py first)
Writes reports/<date>.md          one file per day; a later run on the same day replaces it

"New" means first seen by Radar after the snapshot the previous report ended on.
With no earlier report, it means first seen on the latest snapshot day.

    python3 scripts/report.py
    python3 scripts/report.py --since 2026-11-10    # everything first seen after this day
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from collections import Counter
from pathlib import Path

from pool import effective_tier

ROOT = Path(__file__).resolve().parent.parent
POOL = ROOT / "web" / "data" / "benchmarks.json"
OUT = ROOT / "reports"
SITE = "https://harbor-index.github.io/bench-pool/"
MARK = re.compile(r"<!-- snapshot: (\d{4}-\d{2}-\d{2}) -->")
SINCE = re.compile(r"<!-- since: (\d{4}-\d{2}-\d{2}) -->")
TIER = {"recommend": "Recommend", "hold": "Hold", "no": "No", None: "Not judged yet"}
ORDER = ["recommend", "hold", "no", None]
MODE = {"agentic": "agentic", "modified": "modified-agentic", "non": "non-agentic"}


def previous_snapshot(today: str) -> str | None:
    """Where this report's window starts: the snapshot day the newest earlier report ended on.

    A second run on the same day keeps the window the first one used, so the
    day's report does not shrink to the last few hours.
    """
    mine = OUT / f"{today}.md"
    if mine.exists():
        found = SINCE.search(mine.read_text())
        if found:
            return found.group(1)
    marks = []
    for path in sorted(OUT.glob("*.md")):
        if path.stem < today:
            found = MARK.search(path.read_text())
            if found:
                marks.append(found.group(1))
    return marks[-1] if marks else None


def cell(text: str | None) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def link(item: dict) -> str:
    return f"[{cell(item['name'])}]({SITE}#/b/{item.get('pid') or item['id']})"


RULE_WORDS = {"T2": "the recommend rule for agentic benchmarks", "T3": "the recommend rule for non-agentic benchmarks",
              "T4": "the hold rule", "T0": "the nothing-to-read rule"}


def plain(text: str | None) -> str:
    """The judge writes internal rule codes into its reasons; the report, like the site, uses words."""
    t = re.sub(r"^\s*(?:T\d|B\d)\s*[:;,-]\s*", "", text or "")
    t = re.sub(r",? so T\d\b[^.;]*", "", t)
    t = re.sub(r"\b(T[0234])\b", lambda m: RULE_WORDS[m.group(1)], t)
    t = re.sub(r"\bB[1-6]\b(?: fires)?", "a blocking rule applies", t)
    t = t.replace("no_evidence", "no evidence").replace("the new flag", "the allowance for new benchmarks").replace("new flag", "allowance for new benchmarks")
    return re.sub(r"\b[Mm]ode (?:is )?non\b", "Non-agentic", t)


def score(item: dict) -> str:
    if item.get("best") is None:
        return "—"
    return f"{item['best']:g}% ({ {'own': 'own board', 'aggregator': 'public board', 'paper': 'paper'}[item['basis']] })"


def tier_of(item: dict) -> str | None:
    return effective_tier(item).get("tier")


def reason(item: dict) -> str | None:
    if item.get("manual_tier"):
        return item["manual_tier"].get("reason")
    return plain(item["tier"]["reason"]) if item.get("tier") else item.get("does")


def previous_tiers(today: str) -> dict[str, str | None]:
    changes = POOL.parent / "v1" / "changes"
    before = {}
    for build in reversed(json.loads((changes / "index.json").read_text())):
        if build["generated_at"][:10] != today:
            continue
        for event in json.loads((changes / f"{build['build_id']}.json").read_text())["events"]:
            if event["kind"] == "tier_changed":
                before.setdefault(event["pid"], event["before"])
    return before


def table(items: list[dict]) -> list[str]:
    lines = ["| Benchmark | Type | Class | Best score | Why |", "|---|---|---|---|---|"]
    for it in items:
        lines.append(f"| {link(it)} | {MODE[it['mode']]} | {cell(it['class_name'])} | {score(it)} | {cell(reason(it))} |")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", help="report everything first seen after this day (YYYY-MM-DD)")
    args = parser.parse_args()

    data = json.loads(POOL.read_text())
    meta, items = data["meta"], data["items"]
    names = {c["id"]: c["name"] for c in meta["classes"]}
    for it in items:
        it["class_name"] = names[it["cls"]]
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    last = meta["snapshots"]["last"]
    since = args.since or previous_snapshot(today)
    candidates = [i for i in items if not i["covered"]]

    if since:
        new = [i for i in candidates if i.get("seen") and since < i["seen"] <= last]
        window = f"first seen after {since}, up to {last}"
    else:
        new = [i for i in candidates if i.get("seen") == last]
        window = f"first seen on {last}"
    new.sort(key=lambda i: (ORDER.index(tier_of(i)), i["name"].lower()))
    before = previous_tiers(today)
    moved = [i for i in candidates if i["pid"] in before and before[i["pid"]] != tier_of(i)]
    counts = Counter(tier_of(i) for i in candidates)
    by_tier = Counter(tier_of(i) for i in new)

    out = [
        f"<!-- snapshot: {last} -->" + (f"\n<!-- since: {since} -->" if since else ""),
        f"# bench-pool, {today}",
        "",
        f"Site: <{SITE}> · build `{meta.get('build_id', '?')}` (the same build as the site's data/v1/latest.json)",
        "",
        "## Today",
        "",
        f"- **{len(new)} new benchmarks** ({window}): "
        + ", ".join(f"{by_tier[t]} {TIER[t].lower()}" for t in ORDER if by_tier[t]) + ("." if new else "none."),
        f"- {len(moved)} changed tier today.",
        f"- {counts[None]} candidates are waiting to be judged.",
        "",
        "## The pool",
        "",
        "| | Count |",
        "|---|---|",
        f"| Benchmarks in the pool | {len(items):,} |",
        f"| Already covered by Harbor Index v1 or a Harbor adapter | {len(items) - len(candidates):,} |",
        f"| New candidates | {len(candidates):,} |",
        f"| Recommend | {counts['recommend']:,} |",
        f"| Hold | {counts['hold']:,} |",
        f"| No | {counts['no']:,} |",
        "",
    ]
    for tier in ORDER:
        group = [i for i in new if tier_of(i) == tier]
        if group:
            out += [f"## New: {TIER[tier]} ({len(group)})", "", *table(group), ""]
    if not new:
        out += ["## New", "", "Nothing new in this window.", ""]
    if moved:
        out += ["## Changed tier today", "", "| Benchmark | Was | Now | Why |", "|---|---|---|---|"]
        for it in moved:
            out.append(f"| {link(it)} | {TIER[before[it['pid']]]} | **{TIER[tier_of(it)]}** | {cell(reason(it))} |")
        out.append("")
    out += ["\"Why\" is a one-line reason; each benchmark's page has the quotes behind it.", ""]

    OUT.mkdir(exist_ok=True)
    path = OUT / f"{today}.md"
    path.write_text("\n".join(out))
    print(f"wrote {path.relative_to(ROOT)}: {len(new)} new ({window}), {len(moved)} changed tier, {counts[None]} waiting")


if __name__ == "__main__":
    main()
