"""Stage 7, priority: a level and plain reasons for every included benchmark. No model call.

Reads  data/state/benchmarks.jsonl, profiles.jsonl, signals.jsonl, model_cards.json,
       leaderboards.json, release_reports.jsonl, release_readings.jsonl, score_reviews.jsonl, verification.jsonl,
       harbor_status.jsonl, adapter.json
Writes data/state/priority.jsonl, one line per top-level benchmark whose profile says include "yes"

    python3 -m bp priority
    python3 -m bp priority --state-dir tests/fixtures/state --today 2026-12-05 --out /tmp/priority.jsonl

Family mentions can describe adoption. Results stay with the specific evaluation they measured.

Source rules
  - Model cards count when a frontier lab published them in the last CARD_MONTHS months.
  - TRACKING_BOARDS are maintained and date their own scores; being on one is a reason.
  - SCORE_ONLY_BOARDS contribute results without contributing adoption signals.
  - Other boards are ignored for ranking. Benchmark Saturation is used only for discovery.
The research reader sees the same verified outcome that the index displays.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from collections import Counter
from pathlib import Path

from . import common, scoring, taxonomy
from .collect.reports import key as result_key, review_rows as table_rows
from .judge.release import review_rows as ai_rows
from .judge import scores as external
from .judge import queue, series, verify
from .collect import announcements, boards

# ------------------------------------------------------------------ thresholds

NEW_DAYS = 30               # "new": published (or, when unknown, first seen) at most this many days ago
CARD_MONTHS = 12            # a model card older than this no longer says the benchmark is in use
CARD_VENDORS_SKIP = {"ai2", "alephalpharesearch"}     # labs whose models are small research releases, not the frontier
TRACKING_BOARDS = ("Epoch AI", "Artificial Analysis", "Aider")   # maintained; scores run or collected with dates
SCORE_ONLY_BOARDS = ("LLM Stats", "Harbor Hub")                    # score evidence only, no adoption signal
STARS_SHOWN = 200           # GitHub stars worth stating as a reason
CITATIONS_SHOWN = 20        # citations worth stating as a reason
STAR_GAIN = 300
CITATION_GAIN = 30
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
    profiles = common.by_id(common.read_jsonl(state / "profiles.jsonl"))
    common.apply_relationships(benchmarks, profiles)
    taxonomy.apply(benchmarks, profiles)
    st = {
        "benchmarks": benchmarks,
        "task_scopes": common.read_json(state.parent / "task-scopes.json", {}) or {},
        "by_id": common.by_id(benchmarks),
        "profiles": profiles,
        "reviews": common.by_id(common.read_jsonl(state / "verification.jsonl")),
        "series": common.by_id(common.read_jsonl(state / "series.jsonl")),
        "signals": common.by_id(common.read_jsonl(state / "signals.jsonl")),
        "harbor_status": common.by_id(common.read_jsonl(state / "harbor_status.jsonl")),
        "model_cards": common.read_json(state / "model_cards.json", {}) or {},
        "direct": common.read_json(state / "boards.json", {}) or {},
        "leaderboards": common.read_json(state / "leaderboards.json", {}) or {},
        "release_reports": common.read_jsonl(state / "release_reports.jsonl"),
        "release_readings": common.read_jsonl(state / "release_readings.jsonl"),
        "score_reviews": common.by_id(common.read_jsonl(state / "score_reviews.jsonl")),
        "adapter": common.read_json(state / "adapter.json", {}) or {},
    }
    st["directories"] = series.directories(st)
    sources = common.read_jsonl(state / "score_sources.jsonl")
    st["score_sources"] = {r["id"]: r["documents"] for r in sources}
    st["missed_sources"] = {r["id"]: len(set(r["missed"])) for r in sources if r.get("missed")}
    if st["release_reports"] or (state / "announcements.json").exists():
        st["report_entries"] = announcements.entries(state, st["model_cards"].get("benchmarks", []))
    from bp.link import apply_adapter_prs
    apply_adapter_prs(st, state)
    return st


def report_rows(st: dict, today: dt.date) -> tuple[dict, dict]:
    """Group current release evidence by benchmark, retaining version and protocol limits."""
    reports = st.get("release_reports", [])
    if not reports:
        return {}, {}
    names = name_index(st["benchmarks"])
    by_id = st["by_id"]
    registry = st.get("report_entries", st["model_cards"].get("benchmarks", []))
    match = source_matcher(st["benchmarks"], names)
    targets = {entry["radar_id"]: match(entry) for entry in registry}
    releases = {}
    for b in st["benchmarks"]:
        if b.get("relation") == "version" and b.get("parent"):
            releases.setdefault(top_of(b["id"], by_id), {})[b["name"]] = b["id"]

    def group(rows):
        grouped = {}
        for row in rows:
            bid = targets.get(row["radar_id"])
            if not bid:
                continue
            root = top_of(bid, by_id)
            label = common.norm(row["label"])
            child = names.get(label)
            family = releases.get(root, {})
            if not child and family:
                title = score_edition(row, by_id[root]["name"], family)
                child = family.get(title)
            if child and child != root and top_of(child, by_id) == root:
                if bid not in (root, child):
                    row["scope"] = "variant"
                bid = child
            scope = st.get("task_scopes", {}).get(root, {})
            if bid != root:
                row["via"] = by_id[bid]["name"]
            elif scope.get("name") == by_id[root]["name"] and scope.get("protocols"):
                protocols = scope["protocols"]
                key = next((k for k in sorted(protocols, key=len, reverse=True)
                            if label.startswith(common.norm(k))), scope.get("reports", {}).get(row["url"]))
                spec = protocols.get(key, {})
                target = spec.get("target")
                if target in by_id and target != root and not by_id[target].get("parent"):
                    root = target
                elif spec.get("kind") != "direct":
                    row["scope"] = "variant" if spec.get("kind") == "variant" else "unresolved_protocol"
            if child and top_of(child, by_id) != root:
                row["scope"] = "variant"
            grouped.setdefault(root, []).append(row)
        return grouped

    cells = (r for r in table_rows(registry, reports) if not r["stale"] and r["published"] <= today.isoformat())
    return group(cells), group(ai_rows(registry, reports, st.get("release_readings", []), today))


def report_title(label):
    return re.split(r"\s+[—–|]\s+", label)[0].strip()


def top_of(bid: str, by_id: dict) -> str:
    """Follow `parent` up to the top-level benchmark (guarding against loops)."""
    seen = set()
    while bid in by_id and by_id[bid].get("parent") and bid not in seen:
        seen.add(bid)
        bid = by_id[bid]["parent"]
    return bid


def name_index(benchmarks: list[dict]) -> dict[str, str]:
    """An exact edition title wins over a family alias. Never guess between unrelated projects."""
    by_id = common.by_id(benchmarks)
    names, titles = {}, {}
    for b in benchmarks:
        title = common.norm(b["name"])
        titles.setdefault(title, set()).add(b["id"])
        for raw in [b["name"], b.get("key"), *(b.get("aliases") or [])]:
            if name := common.norm(raw):
                names.setdefault(name, set()).add(b["id"])
    index = {}
    for name, ids in names.items():
        if len(ids) == 1:
            index[name] = next(iter(ids))
            continue
        roots = {top_of(i, by_id) for i in ids}
        if len(roots) == 1:
            exact = titles.get(name, set())
            index[name] = next(iter(exact if len(exact) == 1 else roots))
    return index


def source_matcher(benchmarks, index=None):
    """An ambiguous title must not fall through to another edition in the alias list."""
    if index is None:
        index = name_index(benchmarks)
    titles = {common.norm(b["name"]) for b in benchmarks}

    def match(entry):
        title = common.norm(entry["name"])
        if title in titles or title in index:
            return index.get(title)
        aliases = {index.get(common.norm(name)) for name in entry.get("aliases") or []}
        aliases.discard(None)
        return aliases.pop() if len(aliases) == 1 else None

    return match


def was_read(profile: dict | None) -> bool:
    """A profile counts only when the judge read a paper, a README or a page."""
    return common.has_profile_source(profile)


def mentions(st: dict, today: dt.date | None = None, *, include_scores=True) -> dict[str, dict]:
    """Group mentions by family and route matching source rows to individual editions."""
    index = name_index(st["benchmarks"])
    out: dict[str, dict] = {}
    today = today or common.today()
    oldest_card = (today - dt.timedelta(days=round(CARD_MONTHS * 30.5))).isoformat()

    match = source_matcher(st["benchmarks"], index)

    def slot(entry):
        bid = match(entry)
        if not bid:
            return None, None
        return out.setdefault(top_of(bid, st["by_id"]), {"cards": [], "boards": [], "scores": []}), bid

    for bid, scope in st.get("task_scopes", {}).items():
        bench = st["by_id"].get(bid)
        if bench and not bench.get("parent") and bench["name"] == scope.get("name"):
            out[bid] = {"cards": [], "boards": [], "scores": [], "scope": scope}

    for entry in st["model_cards"].get("benchmarks") or []:
        got, bid = slot(entry)
        if got is None:
            continue
        via = None if bid == top_of(bid, st["by_id"]) else st["by_id"][bid]["name"]
        metric = entry.get("metric") or {}
        if isinstance(metric, str):
            metric = {"name": metric}
        scope = got.get("scope", {}) if not via else {}
        protocols = scope.get("protocols", {})
        for card in entry.get("cards") or []:
            if as_date(card.get("published")) and oldest_card <= str(card["published"])[:10] <= today.isoformat() and common.norm(card.get("vendor") or "") not in CARD_VENDORS_SKIP:
                label = scope.get("reports", {}).get(card.get("url"))
                spec = protocols.get(label, {})
                kind = spec.get("kind", "unresolved" if protocols else "direct")
                got["cards"].append({**card, "via": via, "use": kind, "protocol_name": label})
        if not include_scores:
            continue
        for s in entry.get("scores") or []:
            source = "model card" if s.get("from_card") else "external"
            if s.get("document_type") == "benchmark_leaderboard":
                source = "leaderboard"
            record = {"metric": metric.get("name"), "unit": metric.get("unit"), "direction": metric.get("direction"), **s,
                      "label": entry["name"], "source": source, "via": via}
            spec = next((v for v in protocols.values() if s.get("instrument") in v.get("instruments", [])), {})
            target = spec.get("target")
            if target and target in st["by_id"] and not st["by_id"][target].get("parent"):
                out.setdefault(target, {"cards": [], "boards": [], "scores": []})["scores"].append(record)
            elif protocols and spec.get("kind") != "direct":
                got["scores"].append({**record, "scope": "variant" if spec.get("kind") == "variant" else "unresolved_protocol"})
            else:
                got["scores"].append(record)
    snapshots = st["leaderboards"].get("benchmarks") or []
    for entry in [*snapshots, *boards.entries(st.get("direct", {}))]:
        tracking = entry.get("source") in TRACKING_BOARDS
        if not tracking and entry.get("source") not in SCORE_ONLY_BOARDS:
            continue
        got, bid = slot(entry)
        if got is None:
            continue
        via = None if bid == top_of(bid, st["by_id"]) else st["by_id"][bid]["name"]
        if tracking and not any(b["source"] == entry["source"] and b["via"] == via for b in got["boards"]):
            got["boards"].append({"source": entry.get("source"), "url": entry.get("url"), "models": entry.get("models"), "via": via})
        if not include_scores:
            continue
        rows = entry.get("scores")
        if rows is None and entry.get("top"):
            rows = [{**entry["top"], "date": None, **(entry.get("raw_result") or {})}]
        sources = Counter(r["run_source"] for r in rows or [] if r.get("run_source"))
        for row in rows or []:
            item = {"metric": entry.get("metric"), "context": entry.get("context") or entry.get("description"),
                    "context_url": entry.get("context_url") or entry.get("url"),
                    "url": entry.get("url"), **row,
                    "label": entry["name"], "source": "leaderboard", "via": via, "board": entry["source"],
                    "date": row.get("date") or row.get("reported_at")}
            if sources and not row.get("run_source"):
                item["other_run_sources"] = dict(sources.most_common(3))
            got["scores"].append(item)

    for b in st["benchmarks"]:
        if b.get("parent") and b.get("relation") == "version":
            root = top_of(b["id"], st["by_id"])
            family = out.setdefault(root, {"cards": [], "boards": [], "scores": []})
            family.setdefault("editions", {})[b["name"]] = b["id"]

    if not include_scores:
        return out
    for bid, profile in st.get("profiles", {}).items():
        if "refs" in profile and bid in st["by_id"]:
            out.setdefault(bid, {"cards": [], "boards": [], "scores": []})
    publications = {r["card"]["url"]: r["card"] for r in st.get("release_reports", [])}
    for reports in report_rows(st, today):
        for root, items in reports.items():
            got = out.setdefault(root, {"cards": [], "boards": [], "scores": []})
            for item in items:
                card = publications[item["url"]]
                use = {"vendor": card.get("vendor"), "url": item["url"], "published": item["published"],
                       "via": item.get("via"), "label": item["label"], "quote": item.get("quote")}
                if item.get("scope") not in ("variant", "unresolved_protocol"):
                    got.setdefault("reports", []).append(use)
                value = str(item["value"])
                row = {k: item[k] for k in ("label", "model", "url", "header", "table", "row", "column", "block",
                                            "quote", "context", "attribution", "via", "scope", "evidence", "denominator") if k in item}
                if value.endswith("%"):
                    row.update(unit="percent", scale=100)
                got["scores"].append({**row, "model": item.get("header") or item["model"],
                                      "score": float(value.rstrip("%")), "date": item["published"],
                                      "source": "release report"})

    for root, info in list(out.items()):
        name = st["by_id"][root]["name"]
        for row in info["scores"]:
            for field in ("instrument", "version", "label"):
                child = index.get(common.norm(str(row.get(field) or "")))
                if field == "version" and child and st["by_id"][child].get("relation") == "version":
                    continue  # Match release numbers without discarding decimal points.
                if child and child != root and (field == "instrument" or top_of(child, st["by_id"]) == root):
                    row["via"] = st["by_id"][child]["name"]
                    break
            if title := score_edition(row, name, info.get("editions", ())):
                if row.get("via") and row["via"] != title:
                    row["scope"] = "variant"
                else:
                    row["via"] = title
        for kind, title, item in edition_items(st, root, info):
            child = info.get("editions", {}).get(title) or index.get(common.norm(title))
            if not child or child == root or top_of(child, st["by_id"]) != root:
                continue
            # Version-specific rows can locate material before a separate assessment exists.
            confirmed = st.get("profiles", {}).get(child, {}).get("edition")
            if confirmed or title in info.get("editions", {}):
                direct = out.setdefault(child, {"cards": [], "boards": [], "scores": []})
                direct.setdefault(kind, []).append({**item, "via": None})
        # A family page can describe a particular release. Review its raw rows against
        # both scopes independently, since even a shared release can have different splits.
        edition = st.get("profiles", {}).get(root, {}).get("edition") or {}
        if current := match_edition(edition.get("name"), name, info.get("editions")):
            for row in info["scores"]:
                if row.get("via") == current and row.get("scope") != "variant":
                    row["via"] = None
    for bid, info in out.items():
        root = top_of(bid, st["by_id"])
        if root != bid and (siblings := out.get(root, {}).get("editions")):
            info["siblings"] = siblings
        if info.get("reports"):
            info["reports"] = list({(r["url"], r["via"]): r for r in info["reports"]}.values())
        # Identical source rows share a review key. Keep distinct settings and sources.
        info["scores"] = list({json.dumps(r, sort_keys=True): r for r in info["scores"]}.values())
    return out


# ------------------------------------------------------------------ scores

def edition_items(st, root, info):
    """Route the original source row, never the parent's score decision."""
    for kind in ("scores", "cards", "boards", "reports"):
        for item in info.get(kind, []):
            if item.get("via"):
                yield kind, item["via"], item
    if not info.get("editions"):
        return
    profile = st.get("profiles", {}).get(root)
    if not profile:
        return
    by_id = {bid: title for title, bid in info["editions"].items()}
    for target, rows in external.groups(st, {root: info}):
        for key, row in rows.items():
            fields = st["score_reviews"].get(key, {}).get("fields", {})
            for decision in fields.get("results", [fields]):
                decision = external.respect_source(row, decision, target)
                if decision.get("scope") not in ("variant", "overall") or not (title := by_id.get(decision.get("edition_id"))):
                    continue
                if "documents" in row:
                    # An edition with the same source packet already reads the original table.
                    sources = st.get("score_sources", {}).get(decision["edition_id"], ())
                    if any(doc["input"] == row["documents"] for doc in sources):
                        continue
                    keys = ("model", "score", "metric", "unit", "denominator", "version", "source", "url", "quote", "raw_value")
                    yield "scores", title, {k: decision[k] for k in keys if k in decision}
                else:
                    yield "scores", title, row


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


def attention(sig: dict | None) -> list[str]:
    """Display adoption and growth as context for the reader."""
    sig = sig or {}
    reasons = []
    gh = sig.get("github") or {}
    stars = gh.get("stars")
    cites = (sig.get("citations") or {}).get("count")
    sg, cg = growth(sig.get("history"), "stars"), growth(sig.get("history"), "citations")
    if stars is not None and (stars >= STARS_SHOWN or (sg and sg[0] >= STAR_GAIN)):
        text = f"{stars:,} GitHub stars"
        if sg and sg[0] > 0:
            text += f", +{sg[0]:,} in the last month"
        reasons.append(text)
    if cites is not None and (cites >= CITATIONS_SHOWN or (cg and cg[0] >= CITATION_GAIN)):
        text = f"{cites:,} citations"
        if cg and cg[0] >= CITATION_GAIN:
            text += f", +{cg[0]:,} in the last month"
        reasons.append(text)
    return reasons


def area_gaps(st: dict) -> tuple[dict[int, int], set[int]]:
    """Adapters merged or in progress per area (top-level benchmarks), and the areas in the lowest third.

    All areas are counted, empty ones included. Ties go into the gap: an area is in it when its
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


def match_edition(version, parent, editions, *, short=True):
    """Resolve an explicit label or a unique release number within this family."""
    if not version or not editions:
        return None
    version = str(version).strip()

    def title_key(text):
        # A release suffix can be written 2, v2 or 2.0. Preserve 2.1, 2.10 and 21.
        text = re.sub(r"(?<![a-z])v(?=\d)", "", text, flags=re.I)
        return result_key(re.sub(r"(?<![\d.])(\d+)\.0$", r"\1", text))

    # Keep the edition qualifier in labels such as “Demo Pro test set (v2)”.
    version = re.sub(r"(?:\s+test set)?\s*\(v(?:ersion\s*)?(\d+(?:\.\d+)*)\)$", r" \1", version, flags=re.I).strip()
    label = title_key(version)
    matches = [t for t in editions if title_key(t) == label]
    if not matches and short:
        if re.fullmatch(r"(?:v(?:ersion\s*)?)?\d+(?:\.\d+)*", version, re.I):
            number = re.sub(r"^version\s*", "", label)
            matches = [t for t in editions if (m := re.search(r"(?:^|[ _-])v?(\d+(?:\.\d+)*)$", t, re.I))
                       and title_key(m[1]) == number]
        else:
            matches = [t for t in editions if title_key(t) == title_key(parent) + label]
    return matches[0] if len(matches) == 1 else None


def score_edition(row, family, editions):
    """Route a qualified instrument or row to a reader. This grants no credit."""
    if not editions:
        return None
    if row.get("version"):
        return match_edition(row["version"], family, editions)
    instrument = re.sub(r"(?<=\d)_(?=\d)", ".", row.get("instrument") or "")
    title = match_edition(instrument, family, editions, short=False)
    if title:
        return title
    label = report_title(row.get("label") or "")
    title = match_edition(label, family, editions, short=False)
    if title:
        return title
    # Some tables append the agent name and its separate version to the evaluation label.
    head = re.match(r"^(.+?[\s_-]v?\d+(?:\.\d+)*)\s+", label, re.I)
    return match_edition(head[1], family, editions, short=False) if head else None


def select_scores(bench, profile, ment, today):
    # A report excerpt may identify the edition. Only its score review establishes comparability.
    report_urls = {r["url"] for r in ment["scores"] if r.get("source") == "release report" and r.get("url")}
    scores = []
    for result in [profile.get("best_reported"), *(profile.get("other_results") or [])]:
        if result and result.get("url") not in report_urls:
            scores.append({**result, "source": result.get("source") or "profile",
                           "date": bench.get("published") if result.get("source") == "paper" else result.get("date")})
    results = scores + ment["scores"]
    return scoring.select(results, profile.get("tasks_count"), today=today, populations=profile.get("populations"))


def prepare_scores(st, ment, today):
    """Keep the best comparable result separate from unresolved evidence."""
    st["pending_scores"] = external.apply_reviews(st, ment, today)
    dates = scoring.model_dates(st.get("leaderboards", {}).get("benchmarks", []), today)
    for info in ment.values():
        for row in info["scores"]:
            release = dates.get((row.get("model") or "").casefold())
            if release and not row.get("model_released"):
                day, provider, source = release
                if not row.get("org") or row["org"].casefold() == provider:
                    row.update(model_released=day, release_source=source)
    st["best_results"] = {}
    st["recent_results"] = {}
    st["coverage"] = {}
    st["score_questions"] = {}
    st["comparison_results"] = {}
    st["reported"] = {}
    for bid, profile in st["profiles"].items():
        if bid in st.get("directories", ()) or bid not in st["by_id"] or not queue.reviewed(profile):
            continue
        best, evidence = select_scores(st["by_id"][bid], profile, ment.get(bid, {"scores": []}), today)
        if best:
            st["best_results"][bid] = scoring.summary(best)
            if recent := scoring.recent(evidence, best):
                st["recent_results"][bid] = recent
        if other := scoring.comparisons(evidence):
            st["comparison_results"][bid] = other
        if native := scoring.reported(evidence):
            st["reported"][bid] = native
        if coverage := scoring.coverage(evidence):
            st["coverage"][bid] = coverage
        if question := scoring.follow_up(evidence, best):
            st["score_questions"][bid] = question


def decide(bench: dict, profile: dict, sig: dict | None, ment: dict | None, status: str | None,
           gaps: tuple[dict, set], today: dt.date, *, review=None) -> dict:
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
        if (ment.get("scope") or {}).get("protocols"):
            text = "Model card mentions include related versions. See confirmed reports below"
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

    reports = [r for r in ment.get("reports", []) if not r["via"]]
    publishers = sorted({r["vendor"] for r in reports if r["vendor"]})
    if publishers:
        reasons.append("Results reported by " + and_list(publishers))

    # attention
    reasons.extend(attention(sig))

    # new
    published, seen = as_date(bench.get("published")), as_date(bench.get("first_seen"))
    is_new = False
    if published and published <= today:
        is_new = (today - published).days <= NEW_DAYS
        if is_new:
            reasons.append(f"Published {days_ago(published, today)}")
    elif seen and seen <= today:
        is_new = (today - seen).days <= NEW_DAYS
        if is_new:
            reasons.append(f"First seen {days_ago(seen, today)}")

    review = review or {}
    best, evidence = select_scores(bench, profile, ment, today)
    pct = best["pct"] if best else None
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

    # Status selects the next action only. Family mentions and contradictory dates
    # remain visible as context but cannot establish direct adoption.
    scope = ment.get("scope") or {}
    cutoff = max(published or dt.date.min, today - dt.timedelta(days=round(CARD_MONTHS * 30.5)))
    valid = [c for c in ment["cards"] if not c.get("via") and common.norm(c.get("vendor") or "")
             and c.get("url") and as_date(c.get("published")) and cutoff <= as_date(c["published"]) <= today]
    vendors = {common.norm(c["vendor"]) for c in valid if c.get("use", "direct") == "direct" and not ment.get("editions")}
    shared = {common.norm(c["vendor"]) for c in valid if c.get("use") == "shared_tasks"}
    variants = {common.norm(c["vendor"]) for c in valid if c.get("use") == "variant"}
    if shared:
        reasons.append("Other evaluations use the same public tasks with separate scoring")
    if variants and not vendors:
        reasons.append("Adoption confirmed for a variant only")
    if scope.get("access") == "samples":
        reasons.append("Only examples are public. Confirm access before adapting")
    boards = {b["source"] for b in ment["boards"] if not b.get("via") and b.get("source") in TRACKING_BOARDS}
    if (has_cards or has_boards) and not (vendors or boards or variants or shared):
        reasons.append("Check version and dates before counting external use")
    quotes = profile.get("quotes") or {}
    available = tasks in PUBLIC and bool(quotes.get("tasks"))
    method = bool(quotes.get("verifier") and set(release.get("verifier") or []) - {"other", "not_stated"})
    grounded = bool(quotes.get("origin") and set(release.get("origin") or []) & {"real_artifacts", "expert_written"})
    reuse = any(quotes.get(k) and release.get(k) in ("yes", "partial") for k in ("oracle", "trajectories"))
    accessible = available and scope.get("access") != "samples"
    level = verify.level(review)
    waiting = "Research assessment pending" if profile.get("input") else "Source review pending"
    reasons.insert(0, review.get("note") or waiting)
    if review.get("gap"):
        reasons.append(review["gap"])
    if grounded:
        reasons.append("Real artifacts or expert-written tasks")
    if reuse:
        reasons.append("Reference answers or trajectories documented")
    if not method:
        reasons.append("Grading method needs review")
    if not available and tasks != "not_released":
        reasons.append("Task availability needs review")
    row = {"id": bench["id"], "level": level, "reasons": reasons, "best": best, "score_pct": pct,
           "score_evidence": evidence, "verification": review or None,
           "tasks_accessible": accessible, "adapter_eligible": accessible and method,
           "direct_vendors": sorted(vendors), "direct_boards": sorted(boards), "new": is_new}
    if reports:
        row["reports"] = [{k: r[k] for k in ("vendor", "url", "published", "label")} for r in reports]
    if gap := scoring.follow_up(evidence, best):
        row["follow_up"] = gap
    if scope:
        row["task_scope"] = {k: v for k, v in scope.items() if k not in ("reports", "protocols")}
        row["task_scope"]["reports"] = [
            {key: c.get(key) for key in ("vendor", "model", "url", "published", "protocol_name", "use")}
            for c in valid if c.get("protocol_name")]
    if done:
        row["done"] = True
    return row


def assessments(st, ment, today, *, children):
    """Rate concrete evaluations and keep series pages available for navigation."""
    gaps = area_gaps(st)
    for b in st["benchmarks"]:
        bid = b["id"]
        if bool(b.get("parent")) != children:
            continue
        prof = st["profiles"].get(bid, {})
        if prof.get("include") != "yes" or not was_read(prof) or (children and not prof.get("edition")):
            continue
        if bid in st.get("directories", ()):
            yield {"id": bid, "level": None, "series_only": True, "reasons": [], "score_evidence": []}
            continue
        status = st["harbor_status"].get(bid, {}).get("status")
        row = decide(b, prof, st["signals"].get(bid), ment.get(bid), status, gaps, today,
                     review=verify.current(st, b))
        if recent := st.get("recent_results", {}).get(bid):
            row["recent"] = recent
        for key in ("comparison_results", "reported", "coverage"):
            if results := st.get(key, {}).get(bid):
                row[key] = results
        yield row


def edition_rows(st, ment, today):
    return {row["id"]: row for row in assessments(st, ment, today, children=True)}


def compute(st: dict, today: dt.date) -> list[dict]:
    ment = mentions(st, today)
    prepare_scores(st, ment, today)
    return list(assessments(st, ment, today, children=False))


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
    for r in sorted(rows, key=lambda r: ((*LEVELS, None).index(r["level"]), r["id"])):
        name = st["by_id"][r["id"]].get("name")
        label = "series" if r.get("series_only") else r["level"] or "pending"
        common.say(f"  {label:8} {r['id']} {name}{' (done)' if r.get('done') else ''}: {'; '.join(r['reasons'][:4])}")
    result = {"attempted": len(rows), "ok": len(rows), "failed": 0, "levels": levels,
              "pending": sum(not r["level"] and not r.get("series_only") for r in rows),
              "done": sum(1 for r in rows if r.get("done"))}
    common.say("RESULT " + json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
