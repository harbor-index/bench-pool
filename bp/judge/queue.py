"""What is due for each task, and the paths and prompt files both backends share.

screen:  new candidates and rejected leads with new material.
profile: benchmarks and editions with relevant source material that have
         - no profile ("new" or "edition"), or
         - a superseded reading ("upgrade", bounded on daily runs), or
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
import json
from pathlib import Path

from bp import common, taxonomy
from bp.collect.harbor import HUB_PAGE
from bp.judge import packets, records, schema

TASKS = ("screen", "profile")
STATE_FILE = {"screen": "screen.jsonl", "profile": "profiles.jsonl"}
PROMPTS = Path(__file__).resolve().parent / "prompts"
SCOPE = (PROMPTS / "scope.md").read_text().strip()
RETRY_UNREADABLE_DAYS = 7
REFRESH_LIMIT = 40
RELEASE_DAYS = 3
EDITION_LIMIT = 3
UPGRADE_LIMIT = 16


def prompt(task: str) -> tuple[str, str]:
    """(version, text) of a task's prompt file. The first line is `version: <name>`."""
    first, _, rest = (PROMPTS / f"{task}.md").read_text().partition("\n")
    if not first.startswith("version:"):
        raise ValueError(f"{task}.md must start with a line 'version: ...'")
    rest = rest.replace("{{taxonomy}}", taxonomy.prompt())
    if task == "profile":
        rest = rest.replace("{{scope}}", SCOPE).replace("{{example}}", json.dumps(schema.EXAMPLES[task]))
    return first.split(":", 1)[1].strip(), rest.strip() + "\n"


PROFILE_VERSION, _instructions = prompt("profile")
PROFILE_CRITERIA = common.digest(_instructions)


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


def screen_text(candidate: dict) -> str:
    """The same input drives screening and the decision to reconsider a rejected lead."""
    lines = [f"id: {candidate['rid']}", f"title: {candidate.get('title') or ''}"]
    links = [l["url"] for l in (candidate.get("links") or [])[:4] if l.get("url")]
    if sources := candidate.get("sources"):
        lines.append("source: " + ", ".join(sources[:3]))
    if origin := candidate.get("origin"):
        lines.append("origin: " + origin)
    if links:
        lines.append("links: " + " ; ".join(links))
    lines.append("text: " + ((candidate.get("summary") or "")[:1500] or "(none)"))
    return "\n".join(lines)


def screen_due(candidates: Path, state_dir: Path, ids: list[str] | None = None, force: bool = False,
               *, restricted=False) -> list[dict]:
    previous = common.by_id(common.read_jsonl(Path(state_dir) / STATE_FILE["screen"]))
    selected = set(ids or [])
    due = []
    for c in common.read_jsonl(Path(candidates)):
        rid = c.get("rid")
        if not rid or (restricted and rid not in selected):
            continue
        old = previous.get(rid)
        if not old or (force and rid in selected):
            due.append(c)
        elif not old["bench"]:
            digest = old.get("input")
            if digest and digest != common.digest(screen_text(c)):
                due.append(c)
            elif not digest and c.get("origin") == "leaderboard" and c.get("summary") and c.get("links"):
                due.append(c)
    return order(due, ids or [], "rid")


def benchmarks(state_dir: Path) -> list[dict]:
    return [b for b in common.read_jsonl(Path(state_dir) / "benchmarks.jsonl") if b.get("id") and not b.get("parent")]


def recent_failure(row, today=None):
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
    if not failed and needs_backfill(row, version):
        return "upgrade"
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


def current_profile(row, version):
    return (row.get("judged_by", {}).get("prompt") == version
            and row.get("criteria", PROFILE_CRITERIA) == PROFILE_CRITERIA)


def reviewed(row, version=PROFILE_VERSION):
    return common.has_profile_source(row) and row.get("include") == "yes" and current_profile(row, version)


def needs_backfill(row, version=PROFILE_VERSION):
    return common.has_profile_source(row) and row.get("include") == "yes" and not current_profile(row, version)


def hub_sources(state, benches):
    """Use today's catalogue before repository scanning and packaging decisions."""
    from bp.link import Index, hub_matches

    harbor = common.read_json(state / "harbor.json", {})
    if not harbor.get("hub"):
        return common.by_id(common.read_jsonl(state / "harbor_status.jsonl"))
    sources = {}
    for hub, bid, _ in hub_matches(Index(benches), harbor):
        if bid:
            sources.setdefault(bid, {"evidence": []})["evidence"].append({"kind": "hub", "ref": hub["slug"]})
    return sources


def source_index(state, st):
    """Reconstruct the profile reader's sources for later stages."""
    from bp import priority

    return common.by_id(targets(st["benchmarks"], hub_sources(state, st["benchmarks"]),
                                priority.mentions(st), st["direct"]))


def select_reads(state, st, jobs, limit, source):
    """Keep missing documents pending without spending a model slot on them."""
    selected, missing = [], 0
    sources = None
    for job in jobs:
        if len(selected) == limit:
            break
        if reference := source(job):
            bid, digest = reference
            if not records.source_path(state, digest).is_file():
                if sources is None and digest == st["profiles"][bid]["input"]:
                    sources = source_index(state, st)
                if not sources or not records.sources(state, digest, sources.get(bid)):
                    common.warn(f"{bid}: waiting for the original source material")
                    missing += 1
                    continue
        selected.append(job)
    return selected, missing


def targets(benchmarks, statuses, mentions=None, direct=None):
    """Prefer an edition's own material. Shared documents need an explicit edition match."""
    from bp.collect import boards
    from bp.priority import match_edition, source_matcher

    by_id = common.by_id(benchmarks)
    versions, related = {}, {}
    for child in benchmarks:
        if child.get("relation") in ("version", "subset") and child.get("parent"):
            related.setdefault(child["parent"], set()).add(child["name"])
        if child.get("relation") == "version":
            versions.setdefault(child["parent"], []).append(child["name"])
    # Supply attributed protocols alongside the original sources. Score rows
    # and observation dates belong to the independent external review.
    protocols = {}
    if direct:
        match = source_matcher(benchmarks)
        for entry in boards.entries(direct):
            if entry.get("context") and (bid := match(entry)):
                protocols.setdefault(bid, {})[entry["url"]] = entry["name"] + "\n" + entry["context"]

    for bench in benchmarks:
        bid = bench["id"]
        family = bench.get("parent")
        if family and bench.get("relation") not in ("version", "subset"):
            continue
        descriptions = dict(protocols.get(bid, {}))
        parent = by_id.get(family, {})
        rows = (mentions or {}).get(bid, {}).get("scores", [])
        links = list(bench.get("links", []))
        own = bool(packets.source_urls(bench))
        if family and not own:
            if not descriptions:
                for report in (mentions or {}).get(bid, {}).get("reports", []):
                    if report.get("quote"):
                        descriptions.setdefault(report["url"], report["quote"][:1500])
            descriptions.update({r["context_url"]: r["context"] for r in rows
                                 if r.get("context_url") and r.get("context")})
            links.extend({"url": r["url"]} for r in rows if r.get("url")
                         and r.get("source") in ("paper", "page", "card", "readme"))
        # Include common release documents as leads. Their version and scope must be
        # established in the text, even for a dataset already linked to this family.
        repo = packets.repo_of(parent)
        release = repo and match_edition(repo.split("/")[-1], parent["name"], versions.get(family), short=False)
        if release == bench["name"] and not packets.repo_of(bench):
            bench = dict(bench, repo=repo)
        if family and bench["relation"] == "version" and not own:
            links.extend({"url": url} for url in packets.source_urls(parent)
                         if not release or url != f"https://github.com/{repo}")
        for owner in ([bid, family] if family else [bid]):
            # Shared results pages come after the edition's own material, before the family listing.
            if owner == family and own and bench["relation"] == "version":
                links.extend({"url": url} for url in packets.page_links(parent, project_only=True))
            names = {common.norm(s.replace(".", "-")) for s in
                     [by_id[owner]["name"], *by_id[owner].get("aliases", [])]}
            for source in statuses.get(owner, {}).get("evidence", []):
                if source["kind"] != "hub" or source.get("family"):
                    continue
                slug = source["ref"]
                if common.norm(slug.split("/")[-1]) in names:
                    links.append({"kind": "data", "url": f"{HUB_PAGE}/{slug}"})
        links = list({link["url"]: link for link in links}.values())
        target = dict(bench)
        if bid in related:
            target["related_evaluations"] = sorted(related[bid])
        if links:
            target["links"] = links
        if descriptions:
            target["edition_descriptions"] = descriptions
        if not family or packets.source_urls(target):
            yield target


def needs_edition(bench, row, today=None):
    """A null edition records a completed review with no supported version."""
    return bool(bench.get("parent")) and (
        not row or row.get("include") == "yes" and "edition" not in row and not recent_failure(row, today)
    )


def migration_due(bench, row, version=PROFILE_VERSION, today=None):
    return (not row or not current_profile(row, version)
            or (row.get("include") == "yes" and not row.get("input")) or needs_edition(bench, row, today))


def profile_due(state_dir: Path, cache: packets.Cache, version: str, ids: list[str] | None = None,
                force: bool = False, today: dt.date | None = None, *, backfill=False, restricted=False) -> list[tuple[dict, str]]:
    from bp import priority
    st = priority.load(Path(state_dir))
    rows = st["profiles"]
    ids = ids or []
    selected = set(ids)
    due = {}
    signals = priority.mentions(st, today)
    profiles = targets(st["benchmarks"], hub_sources(state_dir, st["benchmarks"]), signals, st["direct"])
    for bench in profiles:
        if (restricted or (backfill and selected)) and bench["id"] not in selected:
            continue
        row = rows.get(bench["id"])
        if backfill:
            if migration_due(bench, row, version, today):
                due[bench["id"]] = (bench, "backfill")
            continue
        reason = profile_reason(bench, row, version, cache, today)
        if reason in (None, "new") and needs_edition(bench, row, today):
            reason = "edition"
        if reason is None and force and bench["id"] in ids:
            reason = "asked"
        if reason:
            due[bench["id"]] = (bench, reason)
    explicit = {bid: i for i, bid in enumerate(ids)}

    def rank(item):
        bid = item[0]["id"]
        evidence = signals.get(bid, {})
        sig = st["signals"].get(bid, {})
        return (explicit.get(bid, len(ids)), not bool(item[0].get("parent")),
                -len(evidence.get("cards", [])),
                -len(evidence.get("boards", [])), -((sig.get("github") or {}).get("stars") or 0))

    # Stable ties retain the original date and ID ordering.
    ordered = order([b for b, _ in due.values()], ids, "id")
    return sorted([due[b["id"]] for b in ordered], key=rank)


def select_profiles(pending, limit=None, ids=()):
    """A manual budget replaces the daily caps. Previously reviewed items stay out of the queue."""
    if limit:
        return pending[:limit]
    budget = {"edition": EDITION_LIMIT, "upgrade": UPGRADE_LIMIT}
    selected = []
    for bench, reason in pending:
        if reason in budget and bench["id"] not in ids:
            if not budget[reason]:
                continue
            budget[reason] -= 1
        selected.append((bench, reason))
    return selected


def new_sources(bench, profile):
    """Compare source identities with the last read, independent of local cache eviction."""
    read = profile.get("read") or {}
    if not read.get("pages"):
        return False
    seen = set(read["pages"]) | set(read.get("missing", ()))
    seen.update(recent_failure(profile).get("source_urls", ()))
    if paper := packets.arxiv_of(bench):
        if any(f"https://arxiv.org/{kind}/{paper}" in seen for kind in ("html", "pdf")):
            seen.add(f"https://arxiv.org/abs/{paper}")
    return bool(set(packets.source_urls(bench)) - seen)


def refresh_plan(state_dir: Path, cache: packets.Cache, only=None):
    """Choose which documents to check. Only a changed input queues a model call."""
    from bp import priority

    st = priority.load(state_dir)
    rows, signals = st["profiles"], st["signals"]
    due = []
    discovered = set()
    for bench in source_index(state_dir, st).values():
        bid = bench["id"]
        if only is not None and bid not in only:
            continue
        profile = rows.get(bid, {})
        if profile.get("include") not in ("yes", "no"):
            continue
        repo = packets.repo_of(bench)
        gh = signals.get(bid, {}).get("github") or {}
        entry = cache.get(f"https://github.com/{repo}") if repo else None
        fetched = (entry or {}).get("fetched_at") or (entry or {}).get("fetched") or profile.get("judged_at")
        pushed = gh.get("pushed_at") or gh.get("pushed") or ""
        changed = bool(repo and repo.lower() == (gh.get("repo") or "").lower()
                       and fetched and pushed > fetched and not cache.retry_later(entry))
        waiting = ((profile.get("release") or {}).get("tasks") == "not_released"
                   or bool(bench.get("parent") and not profile.get("edition")))
        age = RELEASE_DAYS if waiting else packets.README_DAYS
        if changed or packets.needs_refresh(bench, cache, age):
            if new_sources(bench, profile):
                discovered.add(bid)
            # Leave room for older sources even when many repositories receive daily pushes.
            urls = [u for u, _ in packets.sources(bench)]
            if not urls and (paper := packets.arxiv_of(bench)):
                urls.append(f"https://arxiv.org/abs/{paper}")
            dates = [p.get("failed_on") or p.get("fetched") or "" for p in (cache.get(u) or {} for u in urls)]
            due.append((bench, changed, age, min(dates, default="")))

    def order(item):
        b, changed, age, oldest = item
        gh = signals.get(b["id"], {}).get("github") or {}
        return (b["id"] not in discovered, not changed, age, oldest, not gh.get("pushed"))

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


def refresh(state_dir: Path, cache: packets.Cache, limit: int = REFRESH_LIMIT, only=None) -> dict:
    due = refresh_plan(Path(state_dir), cache, only)
    selected = select_refresh(due, limit)
    failed = 0
    for bench, changed, age, _ in selected:
        try:
            packet = packets.build(bench, cache, web_age=age, repo_changed=changed)
            if packet["notes"]:
                failed += 1
                common.warn(f"refresh {bench['id']}: {packet['notes'][0]}")
        except Exception as err:
            failed += 1
            common.warn(f"refresh {bench['id']}: {err!r}"[:300])
    return {"stale": len(due), "refreshed": len(selected) - failed, "source_errors": failed}
