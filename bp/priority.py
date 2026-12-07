"""Stage 7, priority: a level and plain reasons for every included benchmark. No model call.

Reads  data/state/benchmarks.jsonl, profiles.jsonl, signals.jsonl, model_cards.json,
       leaderboards.json, harbor_status.jsonl, adapter.json
Writes data/state/priority.jsonl, one line per top-level benchmark whose profile says include "yes"

    python3 -m bp priority
    python3 -m bp priority --state-dir tests/fixtures/state --today 2026-12-05 --out /tmp/priority.jsonl

Mentions on model cards and leaderboards are counted for the top-level benchmark even when they name
one of its versions, subsets or ports; the reason then says which. Scores are not shared that way: the
best known score, and so saturation, comes only from scores reported for the benchmark itself, because
MBPP being solved says nothing about MBPP+, and one easy subset does not make the whole benchmark solved.

Which sources count (checked 2026-12-06):
  - Model cards count when a frontier lab published them in the last CARD_MONTHS months.
  - TRACKING_BOARDS are maintained and date their own scores; being on one is a reason.
  - SCORE_ONLY_BOARDS (LLM Stats) list vendor-reported scores; a score from one is shown with the day it
    was collected, but being listed there is not a reason.
  - Any other board is ignored. Benchmark Saturation is a one-off research release whose table last
    changed on 2026-01-18; it is used to discover names only.
A saturated benchmark is Medium at most, and Low unless frontier labs or a maintained board still report it. A profile made without reading anything is ignored.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from . import common

# ------------------------------------------------------------------ thresholds

NEW_DAYS = 30               # "new": published (or, when unknown, first seen) at most this many days ago
ROOM_PCT = 50               # "room": best known score below this percentage
FAR_PCT = 20                # below this the reason says "far from solved"
SATURATED_PCT = 80          # above this a benchmark is saturated: Medium at most
CARD_MONTHS = 12            # a model card older than this no longer says the benchmark is in use
CARD_VENDORS_SKIP = {"ai2", "alephalpharesearch"}     # labs whose models are small research releases, not the frontier
TRACKING_BOARDS = ("Epoch AI", "Artificial Analysis", "Aider")   # maintained; scores run or collected with dates
SCORE_ONLY_BOARDS = ("LLM Stats",)                    # vendor-reported scores, dated by the day they were collected
STARS_SHOWN = 200           # GitHub stars worth stating as a reason
STARS_STRONG = 1000         # GitHub stars that count as strong attention on their own
CITATIONS_SHOWN = 20        # citations worth stating as a reason
CITATIONS_STRONG = 100      # citations that count as strong attention on their own
GROWTH_STARS_STRONG = 300   # stars gained in about a month that count as strong attention ("fast growth")
GROWTH_CITATIONS_STRONG = 30  # citations gained in about a month that count as strong attention
GROWTH_WINDOW = (21, 45)    # a history point this many days before the latest one measures "the last month"
GAP_SHARE = 1 / 3           # areas in the lowest third by adapters merged or in progress give the gap reason

LEVELS = ("critical", "high", "medium", "low")
DONE_STATUSES = ("registry", "hub", "adapter_merged")       # already in Harbor: listed but flagged done
ADAPTED_STATUSES = ("registry", "hub", "adapter_merged", "adapter_review", "adapter_working")  # counted for the gap
PUBLIC = ("public", "partial")


def as_date(text) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def month(text) -> str:
    return str(text or "")[:7]


# ------------------------------------------------------------------ state

def load(state: Path) -> dict:
    """Everything priority and export read, keyed for lookup. Absent files give empty values."""
    benchmarks = common.read_jsonl(state / "benchmarks.jsonl")
    return {
        "benchmarks": benchmarks,
        "by_id": common.by_id(benchmarks),
        "profiles": common.by_id(common.read_jsonl(state / "profiles.jsonl")),
        "signals": common.by_id(common.read_jsonl(state / "signals.jsonl")),
        "harbor_status": common.by_id(common.read_jsonl(state / "harbor_status.jsonl")),
        "model_cards": common.read_json(state / "model_cards.json", {}) or {},
        "leaderboards": common.read_json(state / "leaderboards.json", {}) or {},
        "adapter": common.read_json(state / "adapter.json", {}) or {},
    }


def top_of(bid: str, by_id: dict) -> str:
    """Follow `parent` up to the top-level benchmark (guarding against loops)."""
    seen = set()
    while bid in by_id and by_id[bid].get("parent") and bid not in seen:
        seen.add(bid)
        bid = by_id[bid]["parent"]
    return bid


def name_index(benchmarks: list[dict]) -> dict[str, str]:
    """norm(name, key, alias) -> id. A name shared inside one family goes to the family's top;
    a name two unrelated benchmarks share is dropped rather than guessed."""
    by_id = {b["id"]: b for b in benchmarks}
    index: dict[str, str | None] = {}
    for b in benchmarks:
        for name in {common.norm(n) for n in [b.get("name"), b.get("key"), *(b.get("aliases") or [])] if n}:
            if not name:
                continue
            had = index.get(name, b["id"])
            if had is None or had == b["id"]:
                index[name] = had if had is None else b["id"]
            elif top_of(had, by_id) == top_of(b["id"], by_id):
                index[name] = top_of(b["id"], by_id)
            else:
                index[name] = None
    return {k: v for k, v in index.items() if v}


def was_read(profile: dict | None) -> bool:
    """A profile counts only when the judge read a paper, a README or a page."""
    read = (profile or {}).get("read") or {}
    return bool(read.get("paper") or read.get("readme") or read.get("pages"))


def mentions(st: dict, today: dt.date | None = None) -> dict[str, dict]:
    """Per top-level id: the model cards, leaderboard entries and scores that name it or one of its family."""
    index = name_index(st["benchmarks"])
    out: dict[str, dict] = {}
    today = today or common.today()
    oldest_card = (today - dt.timedelta(days=round(CARD_MONTHS * 30.5))).isoformat()

    def slot(*names: str):
        bid = next((index[common.norm(n)] for n in names if n and common.norm(n) in index), None)
        if not bid:
            return None, None
        return out.setdefault(top_of(bid, st["by_id"]), {"cards": [], "boards": [], "scores": []}), bid

    for entry in st["model_cards"].get("benchmarks") or []:
        got, bid = slot(entry.get("name", ""), *(entry.get("aliases") or []))
        if got is None:
            continue
        via = None if bid == top_of(bid, st["by_id"]) else st["by_id"][bid]["name"]
        lower_better = ((entry.get("metric") or {}) if isinstance(entry.get("metric"), dict) else {}).get("direction") == "lower_is_better"
        for card in entry.get("cards") or []:
            if str(card.get("published") or "") >= oldest_card and common.norm(card.get("vendor") or "") not in CARD_VENDORS_SKIP:
                got["cards"].append({**card, "via": via})
        for s in entry.get("scores") or []:
            got["scores"].append({"score": s.get("score"), "scale": None if lower_better else s.get("scale"), "source": "model card",
                                  "date": s.get("date"), "model": s.get("model"), "via": via})
    for entry in st["leaderboards"].get("benchmarks") or []:
        tracking = entry.get("source") in TRACKING_BOARDS
        if not tracking and entry.get("source") not in SCORE_ONLY_BOARDS:
            continue
        got, bid = slot(entry.get("name", ""))
        if got is None:
            continue
        via = None if bid == top_of(bid, st["by_id"]) else st["by_id"][bid]["name"]
        if tracking:
            got["boards"].append({"source": entry.get("source"), "url": entry.get("url"), "models": entry.get("models"), "via": via})
        top = entry.get("top") or {}
        if top.get("score") is not None:
            got["scores"].append({"score": top["score"], "scale": top.get("scale"), "source": "leaderboard",
                                  "date": top.get("date"), "model": top.get("model"), "via": via, "board": entry.get("source")})
    return out


# ------------------------------------------------------------------ scores

def percent(score, scale) -> float | None:
    """A score as a percentage, or None when it is not one (an Elo, a cost, an unknown scale)."""
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return None
    if scale in (100, 100.0):
        pct = float(score)
    elif scale in (1, 1.0):
        pct = float(score) * 100
    else:
        return None
    return pct if 0 <= pct <= 100 else None


def bucket(pct: float | None, any_score: bool) -> str:
    if pct is None:
        return "Hard to Define" if any_score else "Unknown"
    if pct < 20:
        return "No (<20)"
    if pct < 50:
        return "Somewhat (20-50)"
    if pct <= 80:
        return "Almost (50-80)"
    return "Yes (>80)"


def best_score(scores: list[dict]) -> tuple[str, dict | None]:
    """(saturation bucket, best) over every known score; percentages beat scores on other scales."""
    pcts = [(percent(s.get("score"), s.get("scale")), s) for s in scores if s.get("score") is not None]
    usable = [(p, s) for p, s in pcts if p is not None]
    if usable:
        p, s = max(usable, key=lambda ps: (ps[0], str(ps[1].get("date") or "")))
        best = {"score": round(p, 1), "scale": 100, "source": s["source"], "date": s.get("date")}
        if s.get("via"):
            best["via"] = s["via"]
        return bucket(p, True), best
    if pcts:
        s = pcts[0][1]
        return bucket(None, True), {"score": s.get("score"), "scale": s.get("scale"), "source": s["source"], "date": s.get("date")}
    return "Unknown", None


# ------------------------------------------------------------------ attention

def growth(history: list[dict], field: str) -> tuple[int, int] | None:
    """(gain, days) between the latest point and one about a month before it."""
    points = sorted((p for p in history or [] if as_date(p.get("date")) and p.get(field) is not None), key=lambda p: p["date"])
    if len(points) < 2:
        return None
    last = points[-1]
    for p in points[:-1]:
        days = (as_date(last["date"]) - as_date(p["date"])).days
        if GROWTH_WINDOW[0] <= days <= GROWTH_WINDOW[1]:
            return last[field] - p[field], days
    return None


def attention(sig: dict | None) -> tuple[list[str], bool, dict]:
    """(reasons, strong, numbers) from stars and citations."""
    sig = sig or {}
    reasons, strong = [], False
    gh = sig.get("github") or {}
    stars = gh.get("stars")
    cites = (sig.get("citations") or {}).get("count")
    sg, cg = growth(sig.get("history"), "stars"), growth(sig.get("history"), "citations")
    if stars is not None and (stars >= STARS_SHOWN or (sg and sg[0] >= GROWTH_STARS_STRONG)):
        text = f"{stars:,} GitHub stars"
        if sg and sg[0] > 0:
            text += f", +{sg[0]:,} in the last month"
        reasons.append(text)
        strong |= stars >= STARS_STRONG or bool(sg and sg[0] >= GROWTH_STARS_STRONG)
    if cites is not None and (cites >= CITATIONS_SHOWN or (cg and cg[0] >= GROWTH_CITATIONS_STRONG)):
        text = f"{cites:,} citations"
        if cg and cg[0] > 0 and cg[0] >= GROWTH_CITATIONS_STRONG:
            text += f", +{cg[0]:,} in the last month"
        reasons.append(text)
        strong |= cites >= CITATIONS_STRONG or bool(cg and cg[0] >= GROWTH_CITATIONS_STRONG)
    return reasons, strong, {"stars": stars, "citations": cites, "stars_month": sg[0] if sg else None}


# ------------------------------------------------------------------ area gap

def area_gaps(st: dict) -> tuple[dict[int, int], set[int]]:
    """Adapters merged or in progress per area (top-level benchmarks), and the areas in the lowest third.

    All ten areas are counted, empty ones included. Ties go into the gap: an area is in it when its
    count is at most the count of the area at the one-third mark.
    """
    counts = {a: 0 for a in common.AREAS}
    for b in st["benchmarks"]:
        if b.get("parent") or b.get("area") not in counts:
            continue
        if (st["harbor_status"].get(b["id"]) or {}).get("status") in ADAPTED_STATUSES:
            counts[b["area"]] += 1
    ordered = sorted(counts.values())
    mark = ordered[max(0, int(len(ordered) * GAP_SHARE) - 1)]
    return counts, {a for a, n in counts.items() if n <= mark}


# ------------------------------------------------------------------ the rules

def and_list(items: list[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def days_ago(date: dt.date, today: dt.date) -> str:
    n = (today - date).days
    return "today" if n <= 0 else ("1 day ago" if n == 1 else f"{n} days ago")


def decide(bench: dict, profile: dict, sig: dict | None, ment: dict | None, status: str | None,
           gaps: tuple[dict, set], today: dt.date) -> dict:
    """The priority row for one benchmark. Pure: everything it needs is passed in."""
    ment = ment or {"cards": [], "boards": [], "scores": []}
    reasons: list[str] = []
    release = profile.get("release") or {}
    tasks = release.get("tasks") or "not_stated"

    # model cards
    models = {}
    for c in ment["cards"]:
        key = common.norm(c.get("model") or "")
        if key and (key not in models or str(c.get("published") or "") > str(models[key].get("published") or "")):
            models[key] = c
    has_cards = bool(models)
    if has_cards:
        latest = max(models.values(), key=lambda c: str(c.get("published") or ""))
        when = f" ({month(latest.get('published'))})" if latest.get("published") else ""
        if len(models) == 1:
            text = f"Named on the {latest.get('model')} model card{when}"
        else:
            text = f"Named on {len(models)} frontier model cards in the last {CARD_MONTHS} months, most recently {latest.get('model')}{when}"
        vias = sorted({c["via"] for c in models.values() if c.get("via")})
        if vias:
            text += f" (as {', '.join(vias)})"
        reasons.append(text)

    # leaderboards
    sources = sorted({b.get("source") for b in ment["boards"] if b.get("source")})
    has_boards = bool(sources)
    if has_boards:
        direct = sorted({b["source"] for b in ment["boards"] if b.get("source") and not b.get("via")})
        via: dict[str, set] = {}
        for b in ment["boards"]:
            if b.get("source") and b.get("via") and b["source"] not in direct:
                via.setdefault(b["source"], set()).add(b["via"])
        parts = [and_list(direct)] if direct else []
        parts += [f"{src} as {and_list(sorted(names))}" for src, names in sorted(via.items())]
        reasons.append("Tracked by " + ", and by ".join(parts))

    # attention
    att_reasons, strong, numbers = attention(sig)
    reasons += att_reasons

    # new
    published, seen = as_date(bench.get("published")), as_date(bench.get("first_seen"))
    is_new = False
    if published:
        is_new = (today - published).days <= NEW_DAYS
        if is_new:
            reasons.append(f"Published {days_ago(published, today)}")
    elif seen:
        is_new = (today - seen).days <= NEW_DAYS
        if is_new:
            reasons.append(f"First seen {days_ago(seen, today)}")

    # score: saturation and room
    scores = [s for s in ment["scores"] if not s.get("via")]      # the benchmark's own scores only
    # a vendor-reported listing is used only when nothing better exists: where it disagrees with a
    # maintained leaderboard or a model card (FrontierSWE: 90 against 69.9), the listing is the one in doubt
    firm = [s for s in scores if s.get("board") not in SCORE_ONLY_BOARDS]
    if any(percent(s.get("score"), s.get("scale")) is not None for s in firm):
        scores = firm
    br = profile.get("best_reported") or {}
    if br.get("score") is not None:
        scores.append({"score": br["score"], "scale": br.get("scale"), "source": "paper", "date": bench.get("published")})
    saturation, best = best_score(scores)
    pct = best["score"] if best and best.get("scale") == 100 and saturation not in ("Hard to Define", "Unknown") else None
    where = {"paper": "in the paper", "model card": "on a model card", "leaderboard": "on a leaderboard"}
    if pct is not None:
        label = f"Best known score {pct:g}% {where.get(best['source'], '')}".rstrip()
        if best.get("via"):
            label += f" ({best['via']})"
        if pct < FAR_PCT:
            reasons.append(f"{label}: far from solved")
        elif pct < ROOM_PCT:
            reasons.append(f"{label}: room to improve")
        elif pct > SATURATED_PCT:
            reasons.append(f"{label}: close to solved")
    room = (pct is not None and pct < ROOM_PCT) or (saturation == "Unknown" and is_new)
    if saturation == "Unknown" and is_new:
        reasons.append("No score reported yet")

    # ready
    if tasks == "public":
        reasons.append("Tasks are public")
    elif tasks == "partial":
        reasons.append("Tasks are partly public")
    authors_harbor = (profile.get("harbor_format") or {}).get("value") == "authors" or status == "authors_harbor"
    if authors_harbor:
        reasons.append("Authors already release it in Harbor format")
    elif status == "third_party_harbor":
        reasons.append("A third party already packages it in Harbor format")

    # gap
    counts, gap_areas = gaps
    area = bench.get("area")
    if area in gap_areas:
        area_name = common.AREAS[area][0]
        n = counts.get(area, 0)
        reasons.append(f"No adapter merged or in progress yet in {area_name}" if n == 0 else
                       f"Only {n} adapter{'s' if n != 1 else ''} merged or in progress in {area_name}")

    done = status in DONE_STATUSES
    if done:
        reasons.append({"registry": "Already in the Harbor registry", "hub": "Already on Harbor Hub",
                        "adapter_merged": "Adapter already merged into Harbor"}[status])

    # levels
    named = has_cards or has_boards
    saturated = pct is not None and pct > SATURATED_PCT
    if saturated:
        level = "medium" if named else "low"      # close to solved: never above Medium, and Low unless still reported
    elif named and tasks in PUBLIC:
        level = "critical"
    elif named or strong or (is_new and room and tasks == "public"):
        level = "high"
    elif tasks == "not_released":
        level = "low"                             # the authors say the tasks are not out: nothing to adapt yet
    else:
        level = "medium"                          # public, or simply not said: an unknown is not a no

    row = {"id": bench["id"], "level": level, "reasons": reasons, "saturation": saturation, "best": best, "new": is_new}
    if done:
        row["done"] = True
    return row


def compute(st: dict, today: dt.date) -> list[dict]:
    ment = mentions(st, today)
    gaps = area_gaps(st)
    rows = []
    for b in st["benchmarks"]:
        if b.get("parent"):
            continue
        prof = st["profiles"].get(b["id"])
        if not prof or prof.get("include") != "yes" or not was_read(prof):
            continue
        status = (st["harbor_status"].get(b["id"]) or {}).get("status")
        rows.append(decide(b, prof, st["signals"].get(b["id"]), ment.get(b["id"]), status, gaps, today))
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bp priority", description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--out", type=Path, help="write here instead of <state-dir>/priority.jsonl")
    parser.add_argument("--today", help="pretend it is this day (YYYY-MM-DD)")
    args = parser.parse_args(argv)
    today = as_date(args.today) or common.today()
    st = load(args.state_dir)
    if not st["benchmarks"]:
        common.warn(f"no benchmarks in {args.state_dir}")
        common.say("RESULT " + json.dumps({"attempted": 0, "ok": 0, "failed": 0, "note": "no benchmarks file"}))
        return 1
    rows = compute(st, today)
    common.write_jsonl(args.out or args.state_dir / "priority.jsonl", rows)
    levels = {lv: sum(1 for r in rows if r["level"] == lv) for lv in LEVELS}
    for r in sorted(rows, key=lambda r: (LEVELS.index(r["level"]), r["id"])):
        name = st["by_id"][r["id"]].get("name")
        common.say(f"  {r['level']:8} {r['id']} {name}{' (done)' if r.get('done') else ''}: {'; '.join(r['reasons'][:4])}")
    result = {"attempted": len(rows), "ok": len(rows), "failed": 0, "levels": levels,
              "done": sum(1 for r in rows if r.get("done")),
              "saturation": {s: sum(1 for r in rows if r["saturation"] == s) for s in sorted({r["saturation"] for r in rows})}}
    common.say("RESULT " + json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
