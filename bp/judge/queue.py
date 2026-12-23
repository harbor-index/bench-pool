"""What is due for each task, and the paths and prompt files both backends share.

screen:  candidates in `data/work/candidates.jsonl` with no row in `screen.jsonl`.
profile: benchmarks and editions with relevant source material that have
         - no profile ("new" or "edition"), or
         - stronger unresolved evidence in their own material ("evidence"), or
         - an incompatible prompt version ("prompt", excludes v3 to v4), or
         - a profile whose `input` digest differs from what there is to read now ("input"), or
         - an `unreadable` profile more than 7 days old ("retry").

The queue rebuilds input digests from the page cache. Missing material still listed
as a source postpones a review. Replaced links can supply new material immediately.
`refresh()` is the step that does fetch: it re-reads the sources that are missing or older
than their refetch age, for a bounded number of benchmarks, so a changed README shows up as
a changed digest on the next look.

Explicit IDs come first. Profiles use model cards, tracking boards and stars before recency.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from bp import common, taxonomy
from bp.collect.harbor import HUB_PAGE
from bp.judge import packets

TASKS = ("screen", "profile")
STATE_FILE = {"screen": "screen.jsonl", "profile": "profiles.jsonl"}
PROMPTS = Path(__file__).resolve().parent / "prompts"
RETRY_UNREADABLE_DAYS = 7
REFRESH_LIMIT = 40
RELEASE_DAYS = 3
EDITION_LIMIT = 3
FOLLOW_UP_LIMIT = 3


def prompt(task: str) -> tuple[str, str]:
    """(version, text) of a task's prompt file. The first line is `version: <name>`."""
    first, _, rest = (PROMPTS / f"{task}.md").read_text().partition("\n")
    if not first.startswith("version:"):
        raise ValueError(f"{task}.md must start with a line 'version: ...'")
    rest = rest.replace("{{taxonomy}}", taxonomy.prompt())
    if task == "profile":
        rest = rest.replace("{{results}}", (PROMPTS / "results.md").read_text().strip())
    return first.split(":", 1)[1].strip(), rest.strip() + "\n"


def read_ids(ids: str | None, ids_file: str | None) -> list[str]:
    out: list[str] = []
    if ids:
        out += [p.strip() for p in ids.replace(",", " ").split() if p.strip()]
    if ids_file:
        for line in Path(ids_file).read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                out += line.replace(",", " ").split()
    return list(dict.fromkeys(out))


def order(items: list[dict], ids: list[str], key: str) -> list[dict]:
    rank = {v: i for i, v in enumerate(ids)}
    newest = sorted(items, key=lambda r: str(r.get(key)))                                  # ties: by id
    newest.sort(key=lambda r: str(r.get("first_seen") or r.get("published") or ""), reverse=True)
    return sorted(newest, key=lambda r: rank.get(r.get(key), len(rank)))                    # stable: named ids first


def screen_due(candidates: Path, state_dir: Path, ids: list[str] | None = None, force: bool = False) -> list[dict]:
    done = {r["id"] for r in common.read_jsonl(Path(state_dir) / STATE_FILE["screen"])}
    ids = ids or []
    due = [c for c in common.read_jsonl(Path(candidates))
           if c.get("rid") and (c["rid"] not in done or (force and c["rid"] in ids))]
    return order(due, ids, "rid")


def benchmarks(state_dir: Path) -> list[dict]:
    return [b for b in common.read_jsonl(Path(state_dir) / "benchmarks.jsonl") if b.get("id") and not b.get("parent")]


def recent_failure(row, today):
    """An unsuccessful recheck leaves the good profile and its original date intact."""
    attempt = row.get("last_attempt") or {}
    if not attempt:
        return {}
    today = today or common.today()
    cutoff = today - dt.timedelta(days=RETRY_UNREADABLE_DAYS)
    return attempt if cutoff.isoformat() < attempt["at"][:10] <= today.isoformat() else {}


def profile_reason(bench: dict, row: dict | None, version: str, cache: packets.Cache, today: dt.date | None = None) -> str | None:
    """Why this benchmark is due, or None. `cache` is only read."""
    from bp.judge.store import lost_source

    if row is None:
        return "new"
    failed = recent_failure(row, today)
    # New and naturally due profiles use v4. Backfill v3 explicitly, never on a daily schedule.
    previous = (row.get("judged_by") or {}).get("prompt")
    if not failed and previous != version and (previous, version) != ("profile-3", "profile-4"):
        return "prompt"
    if common.needs_sources(row):
        # A newly recovered primary source should not wait for the retry timer.
        seen = failed.get("source_urls", row.get("source_urls"))
        urls = set(packets.source_urls(bench))
        if urls - set(seen or ()) and (seen is not None or any(l.get("found") for l in bench.get("links") or [])):
            return "source"
        try:
            age = ((today or common.today()) - dt.date.fromisoformat(str(row.get("judged_at"))[:10])).days
        except ValueError:
            age = RETRY_UNREADABLE_DAYS + 1
        if age > RETRY_UNREADABLE_DAYS and not failed:
            return "retry"
    offline = packets.Cache(cache.root, offline=True)
    now = packets.build(bench, offline)
    if now["input"] in (row.get("input"), failed.get("input")) or not packets.has_material(now):
        return None
    if lost_source(row, now["read"]):
        return None
    return "input"


def needs_backfill(row):
    return reviewed(row, "profile-3")


def reviewed(row, version):
    return (common.has_profile_source(row) and row.get("include") == "yes"
            and row.get("judged_by", {}).get("prompt") == version)


def targets(benchmarks, statuses, mentions=None):
    """Prefer an edition's own material. Shared documents need an explicit edition match."""
    by_id = common.by_id(benchmarks)
    for bench in benchmarks:
        if not bench.get("parent"):
            yield bench
            continue
        if bench.get("relation") not in ("version", "subset"):
            continue
        names = {common.norm(s) for s in (bench["name"], bench.get("key"), *bench.get("aliases", []))}
        for source in statuses.get(bench["id"], {}).get("evidence", []):
            if source["kind"] != "hub" or source.get("family"):
                continue
            slug = source["ref"]
            if common.norm(slug.split("/")[-1]) in names:
                url = f"{HUB_PAGE}/{slug}"
                if all(link["url"].rstrip("/") != url for link in bench.get("links", [])):
                    bench = dict(bench, links=[*bench.get("links", []), {"kind": "data", "url": url}])
                break
        if packets.source_urls(bench):
            yield bench
            continue
        rows = (mentions or {}).get(bench["id"], {}).get("scores", [])
        if bench["relation"] != "version" or not rows:
            continue
        urls = [r["url"] for r in rows if r.get("url") and r.get("source") in ("paper", "page", "card", "readme")]
        urls.extend(packets.source_urls(by_id[bench["parent"]]))
        descriptions = {r["context_url"]: r["context"] for r in rows if r.get("context_url") and r.get("context")}
        if urls or descriptions:
            links = [{"url": url} for url in dict.fromkeys(urls)]
            yield dict(bench, links=links, edition_descriptions=descriptions)


def needs_edition(bench, row, today=None):
    """A null edition records a completed review with no supported version."""
    return bool(bench.get("parent")) and (
        not row or row.get("include") == "yes" and "edition" not in row and not recent_failure(row, today)
    )


def follow_ups(priorities, rows, today=None):
    """Revisit a manuscript with stronger unresolved evidence once per document change."""
    from bp.scoring import follow_up

    for entry in priorities:
        row = rows.get(entry["id"]) or {}
        gap = entry.get("follow_up") or follow_up(entry.get("score_evidence", []), entry.get("best"))
        if (gap and gap["source"] in ("paper", "abstract", "page", "card", "readme")
                and row.get("input") and row.get("evidence_checked") != row["input"]
                and not recent_failure(row, today)):
            yield entry["id"]


def profile_due(state_dir: Path, cache: packets.Cache, version: str, ids: list[str] | None = None,
                force: bool = False, today: dt.date | None = None, *, backfill=False) -> list[tuple[dict, str]]:
    from bp import priority
    st = priority.load(Path(state_dir))
    rows = st["profiles"]
    ids = ids or []
    selected = set(ids)
    due = {}
    signals = priority.mentions(st, today, include_scores=not backfill)
    profiles = benchmarks(state_dir) if backfill else targets(st["benchmarks"], st["harbor_status"], signals)
    revisit = set() if backfill else set(follow_ups(common.read_jsonl(state_dir / "priority.jsonl"), rows, today))
    for bench in profiles:
        row = rows.get(bench["id"])
        if backfill:
            if selected and bench["id"] not in selected:
                continue
            if needs_backfill(row):
                due[bench["id"]] = (bench, "backfill")
            continue
        reason = profile_reason(bench, row, version, cache, today)
        if reason in (None, "new") and needs_edition(bench, row, today):
            reason = "edition"
        if not reason and bench["id"] in revisit:
            reason = "evidence"
        if reason is None and force and bench["id"] in ids:
            reason = "asked"
        if reason:
            due[bench["id"]] = (bench, reason)
    explicit = {bid: i for i, bid in enumerate(ids)}

    def rank(item):
        bid = item[0]["id"]
        evidence = signals.get(bid, {})
        sig = st["signals"].get(bid, {})
        return (explicit.get(bid, len(ids)), -len(evidence.get("cards", [])),
                -len(evidence.get("boards", [])), -((sig.get("github") or {}).get("stars") or 0))

    # Stable ties retain the original date and ID ordering.
    ordered = order([b for b, _ in due.values()], ids, "id")
    return sorted([due[b["id"]] for b in ordered], key=rank)


def select_profiles(pending, limit=None, ids=()):
    """A manual budget replaces the daily caps. Previously reviewed items stay out of the queue."""
    if limit:
        return pending[:limit]
    budget = {"edition": EDITION_LIMIT, "evidence": FOLLOW_UP_LIMIT}
    selected = []
    for bench, reason in pending:
        if reason in budget and bench["id"] not in ids:
            if not budget[reason]:
                continue
            budget[reason] -= 1
        selected.append((bench, reason))
    return selected


def refresh_plan(state_dir: Path, cache: packets.Cache):
    """Choose which documents to check. Only a changed input queues a model call."""
    rows = common.by_id(common.read_jsonl(state_dir / "profiles.jsonl"))
    signals = common.by_id(common.read_jsonl(state_dir / "signals.jsonl"))
    due = []
    statuses = common.by_id(common.read_jsonl(state_dir / "harbor_status.jsonl"))
    for bench in targets(common.read_jsonl(state_dir / "benchmarks.jsonl"), statuses):
        bid = bench["id"]
        profile = rows.get(bid, {})
        if profile.get("include") not in ("yes", "no"):
            continue
        repo = packets.repo_of(bench)
        gh = signals.get(bid, {}).get("github") or {}
        entry = cache.get(f"https://github.com/{repo}") if repo else None
        fetched = (entry or {}).get("fetched_at") or (entry or {}).get("fetched") or profile.get("judged_at")
        pushed = gh.get("pushed_at") or gh.get("pushed") or ""
        changed = bool(repo and repo.lower() == (gh.get("repo") or "").lower()
                       and fetched and pushed > fetched)
        waiting = (profile.get("release") or {}).get("tasks") == "not_released"
        age = RELEASE_DAYS if waiting else packets.README_DAYS
        if changed or packets.needs_refresh(bench, cache, age):
            # Leave room for older sources even when many repositories receive daily pushes.
            dates = [(cache.get(u) or {}).get("fetched") or "" for u, _ in packets.sources(bench)]
            due.append((bench, changed, age, min(dates, default="")))

    def order(item):
        b, changed, age, oldest = item
        gh = signals.get(b["id"], {}).get("github") or {}
        return (not changed, age, oldest, not gh.get("pushed"))

    due.sort(key=lambda item: (signals.get(item[0]["id"], {}).get("github") or {}).get("pushed") or "", reverse=True)
    return sorted(due, key=order)


def select_refresh(due, limit):
    """Share the daily budget between pushes, pending releases and older documents."""
    reserve = limit // 4
    selected = due[:limit // 2]
    rest = due[len(selected):]
    waiting = [item for item in rest if item[2] == RELEASE_DAYS]
    selected.extend(waiting[:reserve])
    reserved = {b["id"] for b, *_ in waiting[:reserve]}
    remaining = [item for item in rest if item[0]["id"] not in reserved]
    cut = limit - reserve - len(selected)
    selected.extend(remaining[:cut])
    selected.extend(sorted(remaining[cut:], key=lambda item: item[3])[:reserve])
    return selected


def refresh(state_dir: Path, cache: packets.Cache, limit: int = REFRESH_LIMIT) -> dict:
    due = refresh_plan(Path(state_dir), cache)
    selected = select_refresh(due, limit)
    failed = 0
    for bench, changed, age, _ in selected:
        try:
            packet = packets.build(bench, cache, web_age=age, repo_changed=changed)
            if packet["notes"]:
                common.warn(f"refresh {bench['id']}: {packet['notes'][0]}")
        except Exception as err:
            failed += 1
            common.warn(f"refresh {bench['id']}: {err!r}"[:300])
    return {"stale": len(due), "refreshed": len(selected) - failed}
