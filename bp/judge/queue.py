"""What is due for each task, and the paths and prompt files both backends share.

screen:  candidates in `data/work/candidates.jsonl` with no row in `screen.jsonl`.
profile: benchmarks in `benchmarks.jsonl` with `parent: null` that have
         - no profile ("new"), or
         - an incompatible prompt version ("prompt", excludes v3 to v4), or
         - a profile whose `input` digest differs from what there is to read now ("input"), or
         - an `unreadable` profile more than 7 days old ("retry").

Working out what is due never touches the network: the current digest is rebuilt from the
page cache. When the cache no longer holds a page the stored profile was made from (a fresh
checkout, an evicted cache), nothing can be said and the profile is left alone.
`refresh()` is the step that does fetch: it re-reads the sources that are missing or older
than their refetch age, for a bounded number of benchmarks, so a changed README shows up as
a changed digest on the next look.

Explicit IDs come first. Profiles use model cards, tracking boards and stars before recency.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from bp import common, taxonomy
from bp.judge import packets

TASKS = ("screen", "profile")
STATE_FILE = {"screen": "screen.jsonl", "profile": "profiles.jsonl"}
PROMPTS = Path(__file__).resolve().parent / "prompts"
RETRY_UNREADABLE_DAYS = 7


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


def profile_reason(bench: dict, row: dict | None, version: str, cache: packets.Cache, today: dt.date | None = None) -> str | None:
    """Why this benchmark is due, or None. `cache` is only read."""
    if row is None:
        return "new"
    # New and naturally due profiles use v4. Backfill v3 explicitly, never on a daily schedule.
    previous = (row.get("judged_by") or {}).get("prompt")
    if previous != version and (previous, version) != ("profile-3", "profile-4"):
        last = row.get("last_attempt") or {}
        try:
            if 0 <= ((today or common.today()) - dt.date.fromisoformat(last.get("at","")[:10])).days < RETRY_UNREADABLE_DAYS:
                return None
        except ValueError:
            pass
        return "prompt"
    if common.needs_sources(row):
        # A newly recovered primary source should not wait for the retry timer.
        seen = set(row.get("source_urls") or [])
        urls = set(packets.source_urls(bench))
        if urls - seen and ("source_urls" in row or any(l.get("found") for l in bench.get("links") or [])):
            return "source"
        try:
            age = ((today or common.today()) - dt.date.fromisoformat(str(row.get("judged_at"))[:10])).days
        except ValueError:
            age = RETRY_UNREADABLE_DAYS + 1
        if age > RETRY_UNREADABLE_DAYS:
            return "retry"
        if row.get("include") == "unreadable":
            return None
        # A summary-only profile can gain a cached README before its next retry.
    offline = packets.Cache(cache.root, offline=True)
    now = packets.build(bench, offline)
    if now["input"] == row.get("input"):
        return None
    was = set((row.get("read") or {}).get("pages") or [])
    if not was <= set(now["read"]["pages"]):
        return None                      # the cache lost a page the profile was made from: cannot tell
    return "input"


def needs_backfill(row):
    return reviewed(row, "profile-3")


def reviewed(row, version):
    return (common.has_profile_source(row) and row.get("include") == "yes"
            and row.get("judged_by", {}).get("prompt") == version)


def profile_due(state_dir: Path, cache: packets.Cache, version: str, ids: list[str] | None = None,
                force: bool = False, today: dt.date | None = None, *, backfill=False) -> list[tuple[dict, str]]:
    from bp import priority
    st = priority.load(Path(state_dir))
    rows = st["profiles"]
    ids = ids or []
    selected = set(ids)
    due = {}
    for bench in benchmarks(state_dir):
        row = rows.get(bench["id"])
        if backfill:
            if selected and bench["id"] not in selected:
                continue
            if needs_backfill(row):
                due[bench["id"]] = (bench, "backfill")
            continue
        reason = profile_reason(bench, row, version, cache, today)
        if reason is None and force and bench["id"] in ids:
            reason = "asked"
        if reason:
            due[bench["id"]] = (bench, reason)
    signals = priority.mentions(st, today, include_scores=False)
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


def refresh(state_dir: Path, cache: packets.Cache, limit: int = 40) -> dict:
    """Re-read stale or missing sources of benchmarks that already have a good profile."""
    rows = common.by_id(common.read_jsonl(Path(state_dir) / STATE_FILE["profile"]))
    stale = [b for b in benchmarks(state_dir)
             if (rows.get(b["id"]) or {}).get("include") in ("yes", "no") and packets.needs_refresh(b, cache)]
    stale.sort(key=lambda b: str(rows[b["id"]].get("judged_at")))
    failed = 0
    for bench in stale[:limit]:
        try:
            packets.build(bench, cache)
        except Exception as err:  # noqa: BLE001 - one benchmark's sources must not stop the stage
            failed += 1
            common.warn(f"refresh {bench['id']}: {err!r}"[:300])
    return {"stale": len(stale), "refreshed": min(len(stale), limit) - failed}
