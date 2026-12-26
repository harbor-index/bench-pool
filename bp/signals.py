"""Stage 4, signals: stars, citations and likes for each benchmark, with a weekly history.

Reads  data/state/benchmarks.jsonl (`repo`, `arxiv`, `hf_dataset`)
Writes data/state/signals.jsonl, one line per benchmark id

    python3 -m bp signals                 # everything that is due
    python3 -m bp signals --limit 30      # at most 30 benchmarks
    python3 -m bp signals --import-old    # once: seed from the first version's data/signals.jsonl

A benchmark is due when it was never checked, or was last checked more than 7 days ago
(2 days when it was first seen in the last 30 days, because new ones move fast).
A failed lookup leaves the benchmark due. Reuse other services' answers until they expire.
Missing means "no data", never zero.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import time
from pathlib import Path

from . import common

RECHECK_DAYS = 7          # ask again after a week
RECHECK_DAYS_NEW = 2      # ... or after two days for a benchmark first seen recently
NEW_DAYS = 30             # "recently" for the line above
S2_BATCH = 100            # arXiv ids per Semantic Scholar request (the service allows 500)
S2_WAITS_NO_KEY = (15, 45, 90)   # seconds to wait after each "too many requests" without a key
S2_WAITS_KEY = (5, 15)
GITHUB_NO_TOKEN_CAP = 50  # unauthenticated GitHub allows 60 calls an hour
HISTORY_MAX = 104         # two years of weekly points
S2_URL = "https://api.semanticscholar.org/graph/v1/paper/batch?fields=citationCount,influentialCitationCount"

GONE = (404, 410, 451)    # the thing does not exist (any more): an answer, not a failure


class Stop(Exception):
    """The service is refusing calls (rate limit); stop asking it in this run."""


def as_date(text) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def is_due(bench: dict, row: dict | None, today: dt.date) -> bool:
    checked = as_date((row or {}).get("checked"))
    if checked is None:
        return True
    seen = as_date(bench.get("first_seen"))
    fresh = seen is not None and (today - seen).days <= NEW_DAYS
    return (today - checked).days > (RECHECK_DAYS_NEW if fresh else RECHECK_DAYS)


def add_point(history: list[dict], date: str, stars, citations) -> list[dict]:
    """At most one point per ISO week; the first point of a week stays, so daily commits do not churn."""
    point = {"date": date}
    if stars is not None:
        point["stars"] = stars
    if citations is not None:
        point["citations"] = citations
    if len(point) == 1:
        return history
    week = lambda d: as_date(d).isocalendar()[:2]
    out = sorted((p for p in history if as_date(p.get("date"))), key=lambda p: p["date"])
    for old in out:
        if week(old["date"]) == week(date):
            for key in ("stars", "citations"):      # fill what that week's point did not have
                if key not in old and key in point:
                    old[key] = point[key]
            return out[-HISTORY_MAX:]
    return sorted(out + [point], key=lambda p: p["date"])[-HISTORY_MAX:]


# ------------------------------------------------------------------ the three services

def github(repo: str) -> dict | None:
    """The repository's numbers; None when it is gone. Raises Stop on a rate limit, FetchError otherwise."""
    try:
        d = common.fetch_json(f"https://api.github.com/repos/{repo}", headers=common.github_headers(), timeout=30, tries=2)
    except common.FetchError as err:
        if err.status in GONE:
            return None
        if err.status == 429 or (err.status == 403 and github_exhausted()):
            raise Stop(f"GitHub refused ({err.status}): rate limit reached") from None
        raise                                   # a 403 for one repository (blocked, DMCA) is that repository's failure
    if "stargazers_count" not in d:
        return None
    return {"repo": d.get("full_name") or repo, "stars": d["stargazers_count"], "forks": d.get("forks_count"),
            "created": (d.get("created_at") or "")[:10] or None, "pushed": (d.get("pushed_at") or "")[:10] or None,
            "pushed_at": d.get("pushed_at"), "archived": bool(d.get("archived"))}


def github_exhausted() -> bool:
    """After a 403: is the core rate limit used up? (Asking costs nothing against the limit.)"""
    try:
        d = common.fetch_json("https://api.github.com/rate_limit", headers=common.github_headers(), timeout=20, tries=1)
        return ((d.get("resources") or {}).get("core") or {}).get("remaining", 1) == 0
    except (common.FetchError, ValueError):
        return True                             # cannot tell: stop asking rather than hammer it


def hugging_face(dataset: str) -> dict | None:
    token = os.environ.get("HF_TOKEN")
    try:
        d = common.fetch_json(f"https://huggingface.co/api/datasets/{dataset}",
                              headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=30, tries=2)
    except common.FetchError as err:
        if err.status in GONE or err.status == 401:      # 401: gated or private
            return None
        if err.status == 429:
            raise Stop("Hugging Face refused (429): rate limit") from None
        raise
    if "likes" not in d:
        return None
    return {"dataset": d.get("id") or dataset, "likes": d["likes"], "downloads": d.get("downloads")}


def semantic_scholar(ids: list[str], say=common.say) -> tuple[dict[str, dict | None], str | None]:
    """({arxiv id: block, or None when the service does not know the paper}, problem or None).

    Ids missing from the answer were not asked (the service stopped answering) and stay due.
    Without a key the shared limit is hit often: wait politely a few times, then stop asking.
    """
    key = os.environ.get("S2_API_KEY")
    headers = {"Content-Type": "application/json", **({"x-api-key": key} if key else {})}
    waits = S2_WAITS_KEY if key else S2_WAITS_NO_KEY
    out: dict[str, dict | None] = {}
    for start in range(0, len(ids), S2_BATCH):
        chunk = ids[start:start + S2_BATCH]
        body = json.dumps({"ids": ["ARXIV:" + a for a in chunk]}).encode()
        rows = None
        for attempt in range(len(waits) + 1):
            try:
                rows = common.fetch_json(S2_URL, headers=headers, data=body, timeout=60, tries=1)
                break
            except common.FetchError as err:
                if err.status == 429 and attempt < len(waits):
                    say(f"  Semantic Scholar is rate-limiting{'' if key else ' (no S2_API_KEY)'}; waiting {waits[attempt]}s")
                    time.sleep(waits[attempt])
                    continue
                note = (f"Semantic Scholar stopped answering after {len(out)} of {len(ids)} papers "
                        f"({err.status or 'network error'}: {err.note or 'no detail'}); the rest stay due")
                return out, note
        for arxiv, row in zip(chunk, rows or []):
            out[arxiv] = ({"count": row.get("citationCount"), "influential": row.get("influentialCitationCount"),
                           "source": "semantic scholar"} if row and row.get("citationCount") is not None else None)
        time.sleep(1.1 if key else 3)
    return out, None


# ------------------------------------------------------------------ the first version's file

def import_old(old_path: Path, benchmarks: list[dict], ids: dict, rows: dict[str, dict]) -> dict:
    """Seed rows from the first version's append-only file, which is keyed by name `key`."""
    merged = ids.get("merged") or {}
    final = lambda i: merged.get(i, i)
    have = {b["id"] for b in benchmarks}
    to_id: dict[str, str] = {}
    for key, i in (ids.get("by_key") or {}).items():
        if final(i) in have:
            to_id.setdefault(common.norm(key), final(i))
    for b in benchmarks:                                   # the benchmark's own names win
        for name in [b.get("key"), b.get("name"), *(b.get("aliases") or [])]:
            if name:
                to_id[common.norm(name)] = b["id"]
    lines = sorted(common.read_jsonl(old_path), key=lambda r: r.get("date", ""))
    seeded, unmatched, points = set(), set(), 0
    for line in lines:
        i = to_id.get(common.norm(line.get("key", "")))
        if not i:
            unmatched.add(line.get("key"))
            continue
        row = rows.setdefault(i, {"id": i, "history": []})
        date = line.get("date")
        newer = not row.get("checked") or date >= row["checked"]
        gh, s2, hf = line.get("github"), line.get("s2"), line.get("hf")
        if gh and newer:
            row["github"] = {k: gh.get(k) for k in ("repo", "stars", "forks", "created", "pushed", "archived")}
        if s2 and s2.get("citations") is not None and newer:
            row["citations"] = {"count": s2["citations"], "influential": s2.get("influential"), "source": "semantic scholar"}
        if hf and newer:
            row["hf"] = {"dataset": hf.get("dataset"), "likes": hf.get("likes"), "downloads": hf.get("downloads")}
        before = len(row.get("history") or [])
        row["history"] = add_point(row.get("history") or [], date, (gh or {}).get("stars"), (s2 or {}).get("citations"))
        points += len(row["history"]) - before
        if newer and (gh or s2 or hf):
            row["checked"] = date
        seeded.add(i)
    for i in list(seeded):                                 # a row with no numbers at all says nothing
        if not any(k in rows[i] for k in ("github", "citations", "hf")):
            del rows[i]
            seeded.discard(i)
    return {"old_lines": len(lines), "seeded": len(seeded), "history_points": points, "unmatched_keys": len(unmatched)}


# ------------------------------------------------------------------ main

def retry_cache(bench, row, today, watch_repo):
    """Only a successful request for the same target can be skipped on retry."""
    answered = row.get("last_attempt", {}).get("answered", {})
    keep = {}
    for block, key in (("github", "repo"), ("hf", "hf_dataset"), ("citations", "arxiv")):
        answer = answered.get(block)
        if not answer or answer["target"] != bench.get(key) or is_due(bench, answer, today):
            continue
        if block == "github" and watch_repo and answer["checked"] != today.isoformat():
            continue
        keep[block] = answer
    return keep


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bp signals", description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--limit", type=int, help="look up at most N benchmarks")
    parser.add_argument("--import-old", action="store_true", help="seed from the first version's data/signals.jsonl, then stop")
    parser.add_argument("--old-file", type=Path, default=common.DATA / "signals.jsonl")
    parser.add_argument("--today", help="pretend it is this day (YYYY-MM-DD), for tests")
    parser.add_argument("--all", action="store_true", help="look up everything, due or not")
    args = parser.parse_args(argv)
    common.load_env()
    today = as_date(args.today) or common.today()
    state = args.state_dir
    out_path = state / "signals.jsonl"

    benchmarks = common.read_jsonl(state / "benchmarks.jsonl")
    if not benchmarks:
        common.warn(f"no benchmarks in {state / 'benchmarks.jsonl'}: nothing to do")
        common.say("RESULT " + json.dumps({"attempted": 0, "ok": 0, "failed": 0, "note": "no benchmarks file"}))
        return 1
    rows = common.by_id(common.read_jsonl(out_path))

    if args.import_old:
        if not args.old_file.exists():
            common.warn(f"{args.old_file} does not exist")
            common.say("RESULT " + json.dumps({"attempted": 0, "ok": 0, "failed": 1, "note": "old file missing"}))
            return 1
        ids = common.read_json(state.parent / "ids.json", {}) or {}
        counts = import_old(args.old_file, benchmarks, ids, rows)
        common.write_jsonl(out_path, list(rows.values()))
        common.say(f"imported {counts['seeded']} benchmarks ({counts['history_points']} weekly points) from {counts['old_lines']} old lines; "
                   f"{counts['unmatched_keys']} old keys match no benchmark")
        common.say("RESULT " + json.dumps({"attempted": counts["old_lines"], "ok": counts["seeded"], "failed": 0, **counts, "rows": len(rows)}))
        return 0

    with_target = [b for b in benchmarks if b.get("repo") or b.get("arxiv") or b.get("hf_dataset")]
    waiting = {p["id"] for p in common.read_jsonl(state / "profiles.jsonl")
               if (p.get("release") or {}).get("tasks") == "not_released"}
    due, repo_only = [], set()
    for b in with_target:
        bid = b["id"]
        old = rows.get(bid, {})
        if args.all or old.get("last_attempt") or is_due(b, old, today):
            due.append(b)
        elif b.get("repo") and bid in waiting and old.get("repo_checked", old["checked"]) != today.isoformat():
            repo_only.add(bid)
            due.append(b)
    due.sort(key=lambda b: ((rows.get(b["id"]) or {}).get("checked") or "", b["id"]))      # never checked first, then oldest
    todo = due[: args.limit] if args.limit else due
    common.say(f"{len(benchmarks)} benchmarks, {len(with_target)} with a repository, paper or dataset, {len(due)} due, {len(todo)} to look up")

    has_token = bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    problems: list[str] = []
    if not has_token:
        problems.append(f"GITHUB_TOKEN is not set: at most {GITHUB_NO_TOKEN_CAP} repositories are looked up")

    reuse = {b["id"]: {} if args.all else retry_cache(b, rows.get(b["id"], {}), today, b["id"] in waiting)
             for b in todo}
    arxiv_ids = sorted({b["arxiv"] for b in todo if b.get("arxiv") and b["id"] not in repo_only
                        and "citations" not in reuse[b["id"]]})
    papers, s2_note = semantic_scholar(arxiv_ids) if arxiv_ids else ({}, None)
    if s2_note:
        problems.append(s2_note)

    counts = {"attempted": 0, "ok": 0, "failed": 0, "github": 0, "citations": 0, "hf": 0, "gone": 0}
    stopped: dict[str, str] = {}       # service -> why it is no longer asked in this run
    gh_calls = 0
    for bench in todo:
        old = rows.get(bench["id"], {})
        new: dict = {"id": bench["id"]}
        cached = reuse[bench["id"]]
        answered = dict(cached)
        failed: list[str] = []

        def ask(block: str, service: str, call, target):
            if service in stopped:
                failed.append(f"{service}: not asked")
                return
            try:
                got = call(target)
            except Stop as err:
                stopped[service] = str(err)
                problems.append(f"{err}; the remaining lookups stay due")
                failed.append(str(err))
                return
            except (common.FetchError, ValueError) as err:
                failed.append(f"{service}: {err}"[:160])
                return
            answered[block] = {"target": target, "checked": today.isoformat()}
            if got is None:
                counts["gone"] += 1
                if old.get(block):
                    new[block] = dict(old[block], gone=True)      # keep the last numbers, say it is gone
            else:
                new[block] = got
                counts[block] += 1

        if bench.get("repo") and "github" not in cached:
            if not has_token and gh_calls >= GITHUB_NO_TOKEN_CAP:
                stopped.setdefault("GitHub", "no token")
            gh_calls += 1
            ask("github", "GitHub", github, bench["repo"])
        if bench["id"] in repo_only:
            # Checking for a release does not reset the paper and dataset clocks.
            counts["attempted"] += 1
            counts["failed" if failed else "ok"] += 1
            if not failed:
                old["repo_checked"] = today.isoformat()
                if "github" in new:
                    old["github"] = new["github"]
            continue
        if bench.get("hf_dataset") and "hf" not in cached:
            ask("hf", "Hugging Face", hugging_face, bench["hf_dataset"])
        if bench.get("arxiv") and "citations" not in cached:
            if bench["arxiv"] not in papers:
                failed.append("Semantic Scholar: not answered")
            else:
                answered["citations"] = {"target": bench["arxiv"], "checked": today.isoformat()}
                if papers[bench["arxiv"]] is None:
                    counts["gone"] += 1
                    if old.get("citations"):
                        new["citations"] = old["citations"]
                else:
                    new["citations"] = papers[bench["arxiv"]]
                    counts["citations"] += 1

        counts["attempted"] += 1
        # Only today's observations belong in this week's history.
        new["history"] = add_point(old.get("history") or [], today.isoformat(),
                                   (new.get("github") or {}).get("stars") if not (new.get("github") or {}).get("gone") else None,
                                   (new.get("citations") or {}).get("count") if bench.get("arxiv") in papers and papers.get(bench.get("arxiv")) else None)
        if failed:
            counts["failed"] += 1
            note = "; ".join(failed)
            new["last_attempt"] = {"at": common.now(), "note": note[:200], "answered": answered}
            rows[bench["id"]] = {**old, **new}
            common.say(f"  {bench['id']} {bench.get('name', '')}: kept earlier numbers ({note[:120]})")
        else:
            counts["ok"] += 1
            new.update({block: old[block] for block in cached if block in old})
            # A successful retry must not extend the lifetime of an older answer.
            new["checked"] = min(a["checked"] for a in answered.values())
            if bench["id"] in waiting and "github" in answered and new["checked"] != today.isoformat():
                new["repo_checked"] = answered["github"]["checked"]
            rows[bench["id"]] = new
            gh, ci, hf = new.get("github") or {}, new.get("citations") or {}, new.get("hf") or {}
            parts = [f"{gh['stars']} stars" if "stars" in gh else None, f"{ci['count']} citations" if "count" in ci else None,
                     f"{hf['likes']} likes" if "likes" in hf else None]
            common.say(f"  {bench['id']} {bench.get('name', '')}: {', '.join(p for p in parts if p) or 'nothing found'}")

    common.write_jsonl(out_path, list(rows.values()))
    for problem in problems:
        common.warn("signals: " + problem)
    common.say("RESULT " + json.dumps({**counts, "due": len(due), "rows": len(rows), "problems": problems}))
    return 1 if counts["attempted"] and not counts["ok"] and counts["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
