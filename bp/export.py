"""Stage 8, export: the files the site reads, in web/data/v2/.

Reads  every file in data/state/, data/priority-reviews.json, and data/ids.json and data/work/candidates.jsonl for the funnel
Writes the search and overview data, candidate evidence in stable groups loaded on demand,
       details.json for other records, and meta.json.

    python3 -m bp export
    python3 -m bp export --state-dir tests/fixtures/state --out-dir /tmp/v2 --today 2026-12-05

The Adapter List mirror omits assignees and contacts.
`meta.json` is written last and records each file's size, so the health check can compare runs.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import collections
import datetime as dt
import json
from pathlib import Path
from zlib import crc32

from .collect import boards as direct_boards
from . import common
from . import plan
from .judge import queue, series, verify
from . import priority as prio
from .judge.release import review_rows as ai_rows
from .collect.adapter import canonical
from .link import bench_link_keys, row_status

LEVEL_RANK = {lv: i for i, lv in enumerate(prio.LEVELS)}
ROUTINE_LEVELS = ("critical", "high")
HARBOR_FORMAT = ("authors_harbor", "third_party_harbor")   # packaged by someone else: nothing for the team to adapt
IN_PROGRESS = ("Working", "Under Review")
FILES = ("candidates.json", "areas.json", "adapter.json", "new.json", "index.json", "details.json")
EVIDENCE_FILES = tuple(f"evidence-{i:02}.json" for i in range(64))
SUMMARY_CHARS = 240   # details.json: a short summary per benchmark
LINKS_MAX = 8         # details.json: at most this many links per benchmark
CREDITS = [
    {"name": "Benchmark Radar", "license": "CC BY-NC-SA 4.0", "use": "model cards, benchmark scores, leaderboard snapshots"},
]
EPOCH_CREDIT = {"name": "Epoch AI", "license": "CC BY 4.0", "use": "benchmark leaderboard"}


def evaluation_scope(profile, documents=()):
    evidence = profile.get("evidence") or {}
    keys = ("evaluation", "tasks_count", "collection_count")
    urls = dict.fromkeys(url for key in keys for url in evidence.get(key, []))
    sets = {name: {k: v for k, v in group.items() if k != "refs"}
            for name, group in (profile.get("populations") or {}).items()}
    tables = [{"url": doc["url"], "count": doc["tables"]} for doc in documents if doc.get("tables")]
    return {**{key: profile.get(key) for key in keys}, "scope_sources": list(urls), "populations": sets,
            **({"table_sources": tables} if tables else {})}


def split_evidence(candidates: list[dict], index, details) -> dict:
    """Keep search and comparison fields in the first load."""
    files = {}

    def add(entry, detail):
        bid = entry["id"]
        name = EVIDENCE_FILES[crc32(bid.encode()) % len(EVIDENCE_FILES)]
        entry["detail_file"] = name
        files.setdefault(name, {})[bid] = detail

    for b in index:
        if "assessment" in details.get(b["id"], {}):
            add(b, details.pop(b["id"]))
    for c in candidates:
        detail = {k: c.pop(k) for k in ("score_evidence", "best", "best_reported", "links", "quotes", "release")}
        for key in ("verification", "scope_sources", "populations", "table_sources", "recent",
                    "comparison_results", "reported", "coverage"):
            if key in c:
                detail[key] = c.pop(key)
        add(c, detail)
        if any(r["excluded"] == "unreviewed" for r in detail["score_evidence"]):
            c["pending_review"] = True
        if detail["best"]:
            c["best"] = {"metric": detail["best"].get("metric")}
        c["release"] = {k: v for k, v in (detail["release"] or {}).items()
                        if k in ("tasks", "oracle", "verifier", "trajectories")}
    return files


def as_date(text) -> dt.date | None:
    return prio.as_date(text)


def within(text, days: int, today: dt.date) -> bool:
    d = as_date(text)
    return d is not None and 0 <= (today - d).days < days


def write(out: Path, name: str, obj, sizes: dict) -> None:
    path = out / name
    common.write_json(path, obj, indent=None)
    sizes[name] = path.stat().st_size


def state_of(b: dict, prof: dict | None) -> str:
    if b.get("parent"):
        return "child"
    if not prof:
        return "not_profiled"
    if common.needs_sources(prof):
        return "unreadable"
    return {"yes": "candidate", "no": "excluded"}.get(prof.get("include"), "not_profiled")


def reviewed_priorities(rows: dict, states: dict, history: dict, state="candidate") -> dict:
    effective = {}
    for bid, row in rows.items():
        if states.get(bid) != state or row.get("level") is not None and row["level"] not in LEVEL_RANK:
            continue
        events = history.get(bid)
        if row["level"] and events and events[-1]["mode"] == "manual" and events[-1]["to"] in LEVEL_RANK:
            review = events[-1]
            row = {**row, "auto_level": row["level"], "level": review["to"], "manual_review": review}
        effective[bid] = row
    return effective


def clip(text, n: int):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "\u2026"


def domain(b: dict) -> dict:
    if b.get("area") not in common.AREAS:
        return {"area": None, "sub": None, "domain_source": None}
    sub = b.get("sub")
    return {"area": b["area"], "sub": sub if sub in common.AREAS[b["area"]][1] else None,
            "domain_source": "inferred" if b.get("sub_inferred") else b.get("domain_source", "screen"),
            **({"sub_inferred": True} if b.get("sub_inferred") else {})}


def attention(b: dict, sig: dict, m: dict) -> dict:
    """Compact attention numbers for index entries; zero and unknown values are left out."""
    out = {"stars": (sig.get("github") or {}).get("stars"), "citations": (sig.get("citations") or {}).get("count"),
           "model_cards": len({common.norm(c.get("model") or "") for c in m["cards"]} - {""}),
           "leaderboards": len({x.get("source") for x in m["boards"] if x.get("source")})}
    return {k: v for k, v in out.items() if v}


def adapter_rows(st: dict) -> dict[tuple, dict]:
    return {(r.get("sheet"), r.get("row")): r for r in st["adapter"].get("rows") or []}


def linked_rows(st: dict) -> dict[tuple, str]:
    """(sheet, row) -> benchmark id, from harbor_status."""
    out = {}
    for hs in st["harbor_status"].values():
        for ar in hs.get("adapter_rows") or [hs.get("adapter_row")]:
            if ar:
                out[(ar["sheet"], ar["row"])] = hs["id"]
    return out


def adapter_stage(row: dict) -> str:
    """A dated sheet entry and the current PR can describe different stages."""
    pr = row.get("pr_state")
    if not pr:
        return row.get("status") or ""
    status, _ = row_status({"status": row.get("status"), "pr_state": pr})
    if status == "listed" and row.get("status") in ("Under Review", "Merged"):
        return "Closed"
    return {"adapter_merged": "Merged", "adapter_review": "Under Review",
            "adapter_working": "Working"}.get(status, row.get("status") or "")


def harbor_source(hs: dict) -> dict:
    sources = [e for e in hs.get("evidence", []) if not e.get("family") and e.get("ref")]
    for kind in ("hub", "repo", "registry", "paper"):
        ref = next((e["ref"] for e in sources if e["kind"] == kind), None)
        if not ref:
            continue
        url = None
        if kind == "hub":
            url = "https://hub.harborframework.com/datasets/" + ref
        elif ref.startswith(("https://", "http://")):
            url, ref = ref, None
        elif kind == "repo":
            url = ("https://" if ref.startswith("huggingface.co/") else "https://github.com/") + ref
        return {"where": kind, "url": url, "ref": ref}
    return {}


def build(st: dict, prow: dict[str, dict], today: dt.date, state_dir: Path) -> dict[str, object]:
    by_id, profiles, signals = st["by_id"], st["profiles"], st["signals"]
    states = {bid: state_of(b, profiles.get(bid)) for bid, b in by_id.items()}
    history = common.read_json(state_dir.parent / "priority-reviews.json", {})
    prow = reviewed_priorities(prow, states, history)
    ment = prio.mentions(st, today)
    score_work = plan.score_queue(st, ment, today)
    to_read = [{"id": b["id"], "name": b["name"], "family": by_id[b["parent"]]["name"]}
               for b in queue.targets(st["benchmarks"], st["harbor_status"], ment, st["direct"])
               if queue.needs_edition(b, profiles.get(b["id"]), today)]
    prio.prepare_scores(st, ment, today)
    editions = reviewed_priorities(prio.edition_rows(st, ment, today), states, history, "child")
    sampling = {bid: dict(choice) for bid, choice in series.decisions(st).items()}
    leads, readings = prio.report_rows(st, today)
    reports = st["release_reports"]
    # Pending includes current readings with no matching benchmark in the index.
    active = list(ai_rows(st.get("report_entries", st["model_cards"].get("benchmarks", [])), reports, st["release_readings"], today))

    def excerpts(rows):
        return [{k: v for k, v in row.items() if k not in ("via", "scope")} for row in rows]

    rows_by_key = adapter_rows(st)

    def own_row(bid):
        ref = st["harbor_status"].get(bid, {}).get("adapter_row")
        return rows_by_key.get((ref["sheet"], ref["row"])) if ref else None

    children: dict[str, list] = collections.defaultdict(list)
    for b in st["benchmarks"]:
        if b.get("parent"):
            bid = b["id"]
            child = {"id": bid, "name": b.get("name"), "relation": b.get("relation")}
            if bid in editions:
                p, prof = editions[bid], profiles[bid]
                child.update(edition=prof["edition"], level=p["level"], tasks_count=prof["tasks_count"],
                             tasks=prof["release"]["tasks"], score_pct=p["score_pct"])
                if bid in st["best_results"]:
                    child["best"] = st["best_results"][bid]
                if bid in sampling:
                    child["sampling"] = sampling[bid]
            children[prio.top_of(bid, by_id)].append(child)
    top = [b for b in st["benchmarks"] if not b.get("parent")]

    # ---- candidates
    cands = []
    for b in top:
        if states[b["id"]] != "candidate":
            continue
        prof = profiles[b["id"]]
        p = prow.get(b["id"]) or {}
        sig = signals.get(b["id"]) or {}
        m = ment.get(b["id"]) or {"cards": [], "boards": []}
        hs = st["harbor_status"].get(b["id"]) or {}
        row = own_row(b["id"])
        hf = prof.get("harbor_format") or {}
        br = prof.get("best_reported") or {}
        quotes = {k: clip(v, 200) for k, v in (prof.get("quotes") or {}).items() if v}
        if hf.get("quote"):
            quotes["harbor"] = clip(hf["quote"], 200)
        cands.append({
            "id": b["id"], "name": b.get("name"), **domain(b), "mode": b.get("mode"), "mm": b.get("mm"),
            "published": b.get("published"), "first_seen": b.get("first_seen"), "new": p.get("new"),
            "links": b.get("links") or [], "problem": prof.get("problem"), "highlight": prof.get("highlight"),
            "design": prof.get("design"), "release": prof.get("release"),
            **evaluation_scope(prof, st.get("score_sources", {}).get(b["id"], ())),
            "read_at": prof.get("judged_at"),
            "harbor_format": hf.get("value"), "harbor_format_url": hf.get("url"),
            "best": p.get("best"), "score_pct": p.get("score_pct"),
            "verification": p.get("verification"), "direct_vendors": p.get("direct_vendors", []),
            "direct_boards": p.get("direct_boards", []), "adapter_eligible": bool(p.get("adapter_eligible")),
            **({"report_readings": excerpts(readings[b["id"]])} if b["id"] in readings else {}),
            **({"report_leads": excerpts(leads[b["id"]])} if b["id"] in leads else {}),
            **({"task_scope": p["task_scope"]} if p.get("task_scope") else {}),
            "score_evidence": p.get("score_evidence", []),
            **{k: p[k] for k in ("recent", "comparison_results", "reported", "coverage") if p.get(k)},
            "best_reported": {k: br.get(k) for k in ("score", "scale", "metric", "model")} if br.get("score") is not None else None,
            "quotes": quotes,
            "signals": {"stars": (sig.get("github") or {}).get("stars"), "citations": (sig.get("citations") or {}).get("count"),
                        "likes": (sig.get("hf") or {}).get("likes"),
                        "model_cards": len({common.norm(c.get("model") or "") for c in m["cards"]} - {""}),
                        "leaderboards": sorted({x.get("source") for x in m["boards"] if x.get("source")})},
            "harbor": hs.get("status") or "none", "packaged_by": hs.get("packaged_by"),
            **({"adapter_prs": hs["adapter_prs"]} if hs.get("adapter_prs") and not hs.get("adapter_row") else {}),
            "adapter": {"sheet": row.get("sheet"), "row": row.get("row"), "status": row.get("status") or None,
                        "name": row.get("name"), "link": row.get("link") or None, "pr": row.get("pr") or None,
                        "pr_state": (row.get("pr_state") or {}).get("state")} if row else None,
            "level": p.get("level"), "reasons": p.get("reasons") or [], "done": bool(p.get("done")),
            **({"auto_level": p["auto_level"], "manual_review": p["manual_review"]} if "manual_review" in p else {}),
            "children": children.get(b["id"], []),
            **({"series_only": True} if p.get("series_only") else {}),
            **({"sampling": sampling[b["id"]]} if b["id"] in sampling else {}),
            **({"edition": prof["edition"]} if prof.get("edition") else {}),
            **({"follow_up": p["follow_up"]} if p.get("follow_up") else {}),
        })
    cands.sort(key=lambda c: c["id"])
    cands.sort(key=lambda c: str(c.get("published") or c.get("first_seen") or ""), reverse=True)
    cands.sort(key=lambda c: LEVEL_RANK.get(c["level"], 9))

    # ---- areas
    linked = linked_rows(st)
    areas = []

    def sub_counts(rows, subs):
        counts = {s: {"sub": s, "benchmarks": 0, "candidates": 0} for s in [*subs, None]}
        for b in rows:
            item = counts[domain(b)["sub"]]
            item["benchmarks"] += 1
            item["candidates"] += states[b["id"]] == "candidate"
        return list(counts.values())

    for a, (aname, subs) in common.AREAS.items():
        mine = [b for b in top if b.get("area") == a]
        ids = {b["id"] for b in mine}
        lv = collections.Counter(prow[i]["level"] for i in ids if i in prow)
        hs = collections.Counter((st["harbor_status"].get(i) or {}).get("status") or "none" for i in ids)
        ad = collections.Counter()
        for bid in ids:
            row = own_row(bid)
            if row:
                status = adapter_stage(row)
                ad["merged" if status == "Merged" else "in_progress" if status in IN_PROGRESS
                   else "to_be_taken" if status == "To be taken" else "other"] += 1
        areas.append({"area": a, "name": aname, "subs": subs, "benchmarks": len(mine),
                      "sub_counts": sub_counts(mine, subs),
                      "candidates": sum(states[i] == "candidate" for i in ids),
                      "levels": {k: lv.get(k, 0) for k in prio.LEVELS}, "harbor": dict(sorted(hs.items())),
                      "adapters": {k: ad.get(k, 0) for k in ("merged", "in_progress", "to_be_taken", "other")},
                      "new_7": sum(1 for b in mine if within(b.get("first_seen"), 7, today)),
                      "new_30": sum(1 for b in mine if within(b.get("first_seen"), 30, today))})

    unassigned = [b for b in top if b.get("area") not in common.AREAS]
    if unassigned:
        areas.append({"area": None, "name": "No area yet", "subs": [], "benchmarks": len(unassigned),
                      "sub_counts": sub_counts(unassigned, []),
                      "candidates": sum(states[b["id"]] == "candidate" for b in unassigned),
                      "levels": {k: sum(1 for b in unassigned if (prow.get(b["id"]) or {}).get("level") == k) for k in prio.LEVELS},
                      "harbor": dict(sorted(collections.Counter((st["harbor_status"].get(b["id"]) or {}).get("status") or "none"
                                                                for b in unassigned).items())),
                      "adapters": None,
                      "new_7": sum(1 for b in unassigned if within(b.get("first_seen"), 7, today)),
                      "new_30": sum(1 for b in unassigned if within(b.get("first_seen"), 30, today))})

    # ---- adapter mirror
    level_of = {i: r["level"] for i, r in (prow | editions).items()}
    arows = []
    for r in st["adapter"].get("rows") or []:
        bid = linked.get((r.get("sheet"), r.get("row")))
        hs = st["harbor_status"].get(bid, {})
        history = hs.get("adapter_prs") or r.get("pr_states") or ([r["pr_state"]] if r.get("pr_state") else [])
        parent = prio.top_of(bid, by_id) if bid else None
        listed = [canonical(u) for u in r.get("prs", [])]
        arows.append({"sheet": r.get("sheet"), "row": r.get("row"), "name": r.get("name"), "link": r.get("link"),
                      "domain": r.get("domain"), "mode": r.get("mode"), "status": r.get("status"), "priority": r.get("priority"),
                      "saturated": r.get("saturated"), "include": r.get("include"), "pr": r.get("pr"),
                      "pr_state": (r.get("pr_state") or {}).get("state"), "mismatch": r.get("mismatch"),
                      **({"pr_states": history} if history else {}),
                      "benchmark": bid, "current": adapter_stage(r), "level": level_of.get(bid),
                      **({"parent": parent} if parent != bid else {}),
                      **({"superseded": True} if r.get("superseded") else {}),
                      **({"listed_prs": listed} if listed and listed != [r.get("pr")] else {}),
                      **({"wrong_pr": r["wrong_pr"]} if r.get("wrong_pr") else {})})
    by_sheet = collections.defaultdict(collections.Counter)
    for r in arows:
        by_sheet[r["sheet"] or ""][r["status"] or "(blank)"] += 1
    listed = {r["benchmark"] for r in arows if r["benchmark"] and not r.get("superseded")}
    available = set()
    # Already runnable in Harbor without an adapter from the team: one entry per top-level benchmark, with who packaged it.
    ready: dict[str, dict] = {}
    rank = {"authors": 0, "third_party": 1, "unknown": 2}
    sources = {bid: harbor_source(hs) for bid, hs in st["harbor_status"].items()}
    for bid, hs in st["harbor_status"].items():
        status, by = hs.get("status"), hs.get("packaged_by")
        if bid not in by_id:
            continue
        if status in prio.DONE_STATUSES + HARBOR_FORMAT or by in ("authors", "third_party"):
            available.add(bid)
        elif status not in (None, "none") or any(pr["state"] in ("open", "merged") and not pr.get("migrated")
                                                for pr in hs.get("adapter_prs", [])):
            listed.add(bid)
        if by == "team" or bid not in available or (status == "adapter_merged" and not by):
            continue
        who = by or ("authors" if status == "authors_harbor" else "third_party" if status == "third_party_harbor" else "unknown")
        tid = prio.top_of(bid, by_id)
        source = sources[bid]
        if not source:
            links = by_id[bid].get("links") or []
            url = next((l["url"] for kind in ("code", "data", "paper", "web") for l in links
                        if l.get("kind") == kind and l.get("url")), None)
            source = {"where": "source", "url": url, "ref": None}
        frow = own_row(bid)
        item = {"id": tid, "name": by_id[tid].get("name"), **domain(by_id[tid]), "by": who,
                **({"version": bid} if tid != bid else {}),
                **source, "level": level_of.get(bid),
                "sheet_status": (frow.get("status") or "No status") if frow else None}
        if tid not in ready or (ready[tid].get("version") and (tid == bid or rank[who] < rank[ready[tid]["by"]])):
            ready[tid] = item
    harbor_format = sorted(ready.values(), key=lambda x: ({"authors": 0, "third_party": 1, "unknown": 2}[x["by"]],
                                                          LEVEL_RANK.get(x["level"], 9), str(x["name"]).lower()))
    # A complete edition covers its subsets, but a subset cannot stand in for the whole.
    equivalents = collections.defaultdict(list)
    for bid, choice in sorted(sampling.items()):
        if choice.get("same_work"):
            equivalents[choice["sample"]].append(bid)

    def disposition(row, options):
        bid = row["id"]
        if bid in available:
            return "ready"
        if source := next((i for i in options if i in available), None):
            row["covered_by"] = source
            return "covered"
        if bid in listed or not listed.isdisjoint(options):
            return "underway"
        if row["adapter_eligible"]:
            return "adapt"
        return "grading" if (prow.get(bid) or row).get("tasks_accessible") else "access"

    unresolved = 0
    for row in [*cands, *editions.values()]:
        if row.get("series_only"):
            row["can_suggest"] = False
            continue
        bid = row["id"]
        choice = sampling.get(bid)
        preferred = choice["sample"] if choice else bid
        options = [preferred, *equivalents.get(preferred, ())] if choice and preferred else []
        step = disposition(row, options)
        if preferred and preferred != bid:
            choice["options"] = options
            choice["own_step"] = step
            choice["sample"] = next((i for i in options if level_of.get(i) in ROUTINE_LEVELS), bid)
        if choice and choice["sample"] != bid:
            step = "duplicate" if choice["sample"] else "undecided"
        row["next_step"] = step
        row["can_suggest"] = row["next_step"] == "adapt"
        if not row.get("level") and (row.get("verification") or not series.eligible(by_id[row["id"]], st)):
            row["needs_evidence"] = True
            unresolved += 1

    # A shared paper or codebase warrants a cross-link, not a shared status.
    related = collections.defaultdict(set)
    for bid in listed | available:
        for key in bench_link_keys(by_id[bid]):
            if key[0] in ("repo", "arxiv", "hf"):
                related[key].add(bid)
    for c in cands:
        if c["can_suggest"]:
            other = {i for k in bench_link_keys(by_id[c["id"]]) for i in related.get(k, ())}
            if other:
                c["related_adapters"] = sorted(other)
    suggested = [{k: c[k] for k in ("id", "name", "area", "sub", "domain_source", "level", "reasons")}
                 for c in cands if c["can_suggest"] and c["level"] in ROUTINE_LEVELS]
    edition_suggestions = []
    for bid, row in editions.items():
        if bid in sampling:
            row["sampling"] = sampling[bid]
        if row["can_suggest"] and row["level"] in ROUTINE_LEVELS:
            b = by_id[bid]
            edition_suggestions.append({"id": bid, "name": b["name"], **domain(b), "parent": b["parent"],
                                        "level": row["level"], "score_pct": row["score_pct"],
                                        "reasons": row["reasons"], "sampling": sampling.get(bid)})
    adapter = {"as_of": st["adapter"].get("as_of"),
               "counts": {"by_sheet_status": {s: dict(sorted(c.items())) for s, c in sorted(by_sheet.items())},
                          "by_priority": dict(sorted(collections.Counter(r["priority"] or "(blank)" for r in arows).items())),
                          "linked": sum(1 for r in arows if r["benchmark"]), "rows": len(arows)},
               "rows": arows,
               "mismatches": [{"sheet": r["sheet"], "row": r["row"], "name": r["name"], "mismatch": r["mismatch"]} for r in arows if r["mismatch"]],
               "suggested": suggested, "edition_suggestions": edition_suggestions, "harbor_format": harbor_format}

    # ---- new
    def new_item(b):
        prof = profiles.get(b["id"]) or {}
        return {"id": b["id"], "name": b.get("name"), **domain(b), "mode": b.get("mode"),
                "published": b.get("published"), "first_seen": b.get("first_seen"), "state": states[b["id"]],
                "level": (prow.get(b["id"]) or {}).get("level"), "highlight": prof.get("highlight") if prof.get("include") == "yes" else None}
    recent = sorted((b for b in top if within(b.get("first_seen"), 30, today)), key=lambda b: (b.get("first_seen") or "", b["id"]), reverse=True)
    new = {"today": today.isoformat(),
           "last_7": [new_item(b) for b in recent if within(b.get("first_seen"), 7, today)],
           "last_30": [new_item(b) for b in recent],
           "by_day": dict(sorted(collections.Counter(b["first_seen"][:10] for b in recent).items()))}

    # ---- index: every benchmark, small enough to search in the browser
    def index_item(b):
        hs = (st["harbor_status"].get(b["id"]) or {}).get("status")
        source = sources.get(b["id"], {})
        p = prow.get(b["id"]) or editions.get(b["id"]) or {}
        edition = editions.get(b["id"], {})
        routing = {k: edition[k] for k in ("next_step", "covered_by", "can_suggest", "adapter_eligible",
                                           "needs_evidence", "sampling", "score_pct", "manual_review") if k in edition}
        if edition.get("can_suggest") or edition.get("sampling", {}).get("own_step") == "adapt":
            routing["reasons"] = edition["reasons"]
        return {"id": b["id"], "name": b.get("name"), **domain(b), "mode": b.get("mode"), "published": b.get("published"),
                **routing, **({"series_only": True} if p.get("series_only") else {}),
                "state": states[b["id"]], **({"parent": b["parent"]} if b.get("parent") else {}),
                **({"level": p["level"]} if p else {}), **({"auto_level": p["auto_level"]} if "auto_level" in p else {}),
                **({"first_seen": b["first_seen"]} if b.get("first_seen") else {}),
                **({"harbor": hs} if hs and hs != "none" else {}),
                **({"harbor_url": source["url"]} if source.get("where") == "hub" else {}),
                **attention(b, signals.get(b["id"]) or {}, ment.get(b["id"]) or {"cards": [], "boards": []})}
    index = [index_item(b) for b in sorted(st["benchmarks"], key=lambda b: b["id"])]

    # ---- details: what is known of every benchmark that is not a candidate
    cand_ids = {c["id"] for c in cands}
    details = {}
    for b in sorted(st["benchmarks"], key=lambda b: b["id"]):
        if b["id"] in cand_ids:
            continue
        prof = profiles.get(b["id"]) or {}
        hs = st["harbor_status"].get(b["id"]) or {}
        summary = clip(b.get("summary"), SUMMARY_CHARS)
        d = {"summary": summary if summary and common.norm(summary) != common.norm(b.get("name") or "") else None,
             "sources": b.get("sources") or [],
             "links": [{"url": x.get("url"), "kind": x.get("kind")} for x in (b.get("links") or [])[:LINKS_MAX] if x.get("url")],
             "relation": b.get("relation"), "packaged_by": hs.get("packaged_by"),
             "adapter_prs": hs.get("adapter_prs") if not hs.get("adapter_row") else None,
             "why_not": prof.get("why_not") if prof.get("include") in ("no", "unreadable") else None,
             "identity_note": prof.get("identity_note"), "read_at": prof.get("judged_at")}
        if b["id"] in children:
            d["children"] = children[b["id"]]
        if b["id"] in editions:
            d.update(assessment=editions[b["id"]], edition=prof["edition"], release=prof["release"],
                     design=prof["design"], **evaluation_scope(prof, st.get("score_sources", {}).get(b["id"], ())))
        elif b["id"] in score_work["unconfirmed_editions"]:
            d.update(unconfirmed=True, **evaluation_scope(prof))
        details[b["id"]] = {k: v for k, v in d.items() if v}

    # ---- meta (sizes are added by main)
    ids = common.read_json(state_dir.parent / "ids.json", {}) or {}
    work = state_dir.parent / "work" / "candidates.jsonl"
    screen = common.read_jsonl(state_dir / "screen.jsonl")
    counts = collections.Counter(states.values())
    judges = collections.Counter()
    for task, rows in (("screen", screen), ("profile", profiles.values())):
        for r in rows:
            j = r.get("judged_by") or {}
            judges[(task, j.get("backend"), j.get("model"), j.get("prompt"))] += 1
    boards = st["leaderboards"]
    announcements = common.read_json(state_dir / "announcements.json", {})
    feeds = {label: {"checked": f["checked"], "errors": len(f["errors"])}
             for label, f in announcements.get("feeds", {}).items()}
    sources = {"direct": direct_boards.summary(st.get("direct", {})), "announcements": feeds,
               "model_cards": st["model_cards"].get("as_of"), "leaderboards": boards.get("as_of"),
               "leaderboard_snapshots": {s.get("source"): s.get("crawled") for s in boards.get("snapshots") or []},
               "adapter_list": st["adapter"].get("as_of"),
               "harbor": (common.read_json(state_dir / "harbor.json", {}) or {}).get("as_of"),
               "signals": max((r.get("checked") or "" for r in signals.values()), default=None) or None}
    runs = common.read_jsonl(state_dir / "runs.jsonl")
    last = runs[-1] if runs else None
    last_run = run_summary(last) if last else None
    collected = screened = None
    if work.exists():
        current = {c["rid"] for c in common.read_jsonl(work)}
        collected = len(current)
        screened = len(current.intersection(r["id"] for r in screen))
    # Fresh checkouts omit work files. Reuse only a matching, successful resolution.
    if collected is None and last and str(last.get("ended"))[:10] == today.isoformat():
        resolved = next((s for s in reversed(last["stages"]) if s["stage"].startswith("resolve")), {})
        result = resolved.get("result") or {}
        if resolved.get("exit") == 0 and result.get("benchmarks") == len(st["benchmarks"]):
            collected = result.get("candidates")
            screened = result.get("screened")
    uses_epoch = any(e.get("source") == "Epoch AI" for e in boards.get("benchmarks") or [])
    report_work = [r["card"] for r in plan.report_queue(st)]
    meta = {"generated_at": common.now(), "today": today.isoformat(),
            "funnel": {"records": len(ids.get("by_record") or {}) or None,
                       "candidates": collected,
                       "screened": screened,
                       "benchmarks": len(top),
                       "children": counts["child"],
                       "profiled": len(top) - counts["not_profiled"],
                       "included": counts["candidate"],
                       "waiting": counts["not_profiled"],
                       "excluded": counts["excluded"],
                       "unreadable": counts["unreadable"],
                       "levels": {lv: sum(1 for r in prow.values() if r["level"] == lv) for lv in prio.LEVELS},
                       "series": sum(1 for c in cands if c.get("series_only")),
                       "unrated": sum(not c["level"] and not c.get("series_only") for c in cands),
                       "done": sum(1 for r in prow.values() if r.get("done"))},
            "sources": sources, "last_run": last_run,
            "edition_review": to_read,
            "research_review": {"queued": len(verify.pending(st)), "unresolved": unresolved},
            "score_review": {**score_work, "follow_up": sum(bool(c.get("follow_up")) for c in cands)},
            "report_review": {"reports": len(reports), "queued": len(report_work), "items": report_work,
                              "tables": sum(bool(r.get("cells")) and not r.get("last_error") for r in reports),
                              "readings": sum(len(c.get("report_readings", [])) for c in cands),
                              "pending": len(active) - sum(len(c.get("report_readings", [])) for c in cands)},
            "judges": [{"task": t, "backend": b, "model": m, "prompt": p, "rows": n} for (t, b, m, p), n in sorted(judges.items(), key=str)],
            "credits": CREDITS + ([EPOCH_CREDIT] if uses_epoch else [])}
    evidence = split_evidence(cands, index, details)
    return {"candidates.json": cands, "areas.json": areas, "adapter.json": adapter, "new.json": new, "index.json": index,
            "details.json": details, **evidence, "meta.json": meta}


def run_summary(last):
    connectors = {}
    for stage in last.get("stages", []):
        if stage["stage"] != "collect-sources":
            continue
        for name, stats in ((stage.get("result") or {}).get("connectors") or {}).items():
            limited = stats.get("truncated") or any(q.get("capped") or q.get("incomplete")
                                                    for q in stats.get("queries", {}).values())
            state = "failed" if stats.get("failed") else "partial" if limited or stats.get("errors") else "ok"
            connectors[name] = {"state":state, "fetched":stats.get("fetched"), "written":stats.get("written"),
                                "deferred":stats.get("deferred", 0), "pending":stats.get("pending", 0)}
    return {"started": last.get("started"), "ended": last.get("ended"), "partial": bool(last.get("partial")),
                 "stopped": last.get("stopped"), "stages": len(last.get("stages") or []),
                 "findings": len(last.get("findings") or []),
                 "errors": sum(1 for f in last.get("findings") or [] if f.get("level") == "error"),
                 "run": last.get("run"), "connectors": connectors}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bp export", description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--out-dir", type=Path, default=common.WEB_DATA)
    parser.add_argument("--today", help="pretend it is this day (YYYY-MM-DD)")
    args = parser.parse_args(argv)
    today = as_date(args.today) or common.today()
    st = prio.load(args.state_dir)
    if not st["benchmarks"]:
        common.warn(f"no benchmarks in {args.state_dir}: nothing exported")
        common.say("RESULT " + json.dumps({"attempted": 0, "ok": 0, "failed": 1, "note": "no benchmarks file"}))
        return 1
    prow_path = args.state_dir / "priority.jsonl"
    prow = common.by_id(common.read_jsonl(prow_path))
    if not prow:
        common.warn(f"{prow_path} is missing or empty: levels and reasons are left blank")
    out = build(st, prow, today, args.state_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    sizes: dict[str, int] = {}
    meta = out.pop("meta.json")
    for name, data in out.items():
        write(args.out_dir, name, data, sizes)
    meta["files"] = dict(sizes)
    meta["integrity"] = {name: "sha256-" + base64.b64encode(hashlib.sha256(
        (args.out_dir / name).read_bytes()).digest()).decode() for name in out}
    meta["snapshot_id"] = hashlib.sha256(json.dumps(meta["integrity"], sort_keys=True).encode()).hexdigest()[:16]
    write(args.out_dir, "meta.json", meta, sizes)
    for name, size in sizes.items():
        common.say(f"  {name}: {size:,} bytes")
    counts = {"candidates": len(out["candidates.json"]), "index": len(out["index.json"]),
              "new_7": len(out["new.json"]["last_7"]), "new_30": len(out["new.json"]["last_30"]),
              "adapter_rows": len(out["adapter.json"]["rows"]), "suggested": len(out["adapter.json"]["suggested"]),
              "edition_suggestions": len(out["adapter.json"]["edition_suggestions"]),
              "levels": meta["funnel"]["levels"]}
    common.say("RESULT " + json.dumps({"attempted": len(sizes), "ok": len(sizes), "failed": 0, **counts, "bytes": sizes}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
