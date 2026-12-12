"""Collect from our own searches: arXiv, Hugging Face, GitHub, lab blogs.

    python3 -m bp.collect.sources                     # the last 7 days again, every missing day, the windows
    python3 -m bp.collect.sources --only arxiv,hf     # choose connectors; --help lists all names
    python3 -m bp.collect.sources --repair            # also refetch every short or empty day since START
    python3 -m bp.collect.sources --repair all        # refetch every day since START (never shrinks a file)
    python3 -m bp.collect.sources --days 30           # window connectors: backfill, dating items by creation

Each connector writes a day's records in the shape of a Radar snapshot ({"evidence_items": [...]}),
so the resolve stage treats them like Radar records. Records that could never become a candidate
(no benchmark or agent tag, no traction) are not written.

Per-day connectors (arXiv, HF Daily Papers) can be asked again about any past day, so their files
are a cache: data/raw/sources/<connector>/<day>.json. arXiv lists a day's submissions only once
they are announced, often two to four days later, so the last 7 days are always fetched again; a
day file is replaced only when the new answer has at least as many records as the stored one.
A day with no file since START is always fetched.

Window connectors (GitHub repository search, HF datasets, lab blog feeds) only answer for a recent
window, so their files are the only history and are committed: data/sources/<connector>/<day>.json.
A run adds only items no earlier file has, and merges them into the day file: a day file never
loses an item.

OpenReview is not used: its API answers anonymous clients with a verification challenge, and we do
not get around such checks. NeurIPS Datasets & Benchmarks papers are nearly all on arXiv as well.
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import http.client
import json
import os
import re
import statistics
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from bp import common
from bp.collect import discovery
from bp.common import FetchError, say, warn

OUT = common.SOURCES                     # window connectors: history exists only here, so committed
RAW = common.RAW / "sources"             # per-day connectors: can be fetched again, so cached
REFETCHABLE = {"arxiv", "hf_papers"}
START = dt.date(2026, 10, 18)            # first day our own connectors cover
RECENT = 7                               # per-day connectors: always ask again about the last N days
SUMMARY_CHARS = 1500
CONNECTORS = ("arxiv", "hf", "github", "blogs", *discovery.NAMES)

# Copied from the first version's scripts/candidates.py (bp must not import scripts/): the agent
# words of the Radar rule, and the traction bars that let an untagged record through.
AGENT_TITLE_RE = re.compile(
    r"\bagents?\b|agentic|tool[- ](use|call|calling)|function[- ]calling|computer[- ]use|"
    r"\bGUI\b|web navigation|browser|\bterminal\b|\bMCP\b|long[- ]horizon|embodied|"
    r"repository[- ]level|\bSWE[- ]|deep research",
    re.I,
)
TRACTION = {"upvotes": 10, "stars": 100, "citations": 10, "likes": 20, "downloads": 5000}


# ---------------------------------------------------------------- tagging
# The same two tags Radar gives: "benchmark" and "agentic".
BENCH_TITLE_RE = re.compile(r"bench|\barena\b|\bgym\b|testbed|leaderboard|evaluation suite|\bevals?\b|\bexam\b", re.I)
BENCH_ABS_RE = re.compile(r"\b(?:we|this paper|this work)\s+(?:introduce|present|propose|release|build|construct|curate)s?\b"
                          r"[^.]{0,120}\b(?:benchmark|evaluation suite|testbed|environment|leaderboard)", re.I)
AGENT_ABS_RE = re.compile(r"\b(?:llm|ai|language[- ]model|coding|web|gui|computer[- ]use|research|software)[- ]agents?\b|"
                          r"\bagentic\b|tool[- ](?:use|calling)|computer[- ]use|function[- ]calling|\bMCP\b", re.I)


def tag(title: str, summary: str) -> list[str]:
    cats = []
    if BENCH_TITLE_RE.search(title) or BENCH_ABS_RE.search(summary or ""):
        cats.append("benchmark")
    if AGENT_TITLE_RE.search(title) or (cats and AGENT_ABS_RE.search(summary or "")):
        cats.append("agentic")
    return cats


def record(source: str, title: str, url: str, summary: str = "", published: str | None = None, authors=None,
           orgs=None, links=None, metrics=None, tags=None) -> dict:
    title = re.sub(r"\s+", " ", title or "").strip()
    summary = re.sub(r"\s+", " ", summary or "").strip()
    cats = tag(title, summary)
    if source == "GitHub search" and set(tags or []) & {"agent-evaluation", "llm-benchmark", "llm-evaluation", "agent-benchmark"}:
        cats = ["benchmark", "catalog_candidate"]
    return {
        "source": source, "title": title, "url": url, "summary": summary[:SUMMARY_CHARS],
        "published_at": published, "authors": list(authors or [])[:12], "organizations": list(orgs or []),
        "artifact_urls": [u for u in (links or []) if u and u != url], "metrics": metrics or {},
        "categories": cats, "source_tags": list(tags or []), "event_kind": "released",
    }


def can_pass(rec: dict) -> bool:
    """Only keep what the candidate rule could ever let in: tagged, or with traction."""
    m = rec.get("metrics") or {}
    return bool(rec["categories"]) or any(isinstance(m.get(k), (int, float)) and m[k] >= bar for k, bar in TRACTION.items())


# ---------------------------------------------------------------- day files

def day_path(name: str, day: dt.date) -> Path:
    return (RAW if name in REFETCHABLE else OUT) / name / f"{day.isoformat()}.json"


def read_day(name: str, day: dt.date) -> list[dict] | None:
    path = day_path(name, day)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())["evidence_items"]
    except (ValueError, KeyError):
        return None


def write_day(name: str, day: dt.date, items: list[dict]) -> None:
    """The first version's exact layout: one record a line, so a daily commit is a small diff."""
    path = day_path(name, day)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in items)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(f'{{"connector":"{name}","date":"{day.isoformat()}","evidence_items":[\n{body}\n]}}\n')
    tmp.replace(path)


def should_replace(stored: int | None, new: int) -> bool:
    """A refetch replaces a day file only when it found at least as many records."""
    return stored is None or new >= stored


def suspicious_days(counts: dict[dt.date, int], name: str) -> list[dt.date]:
    """Stored days worth asking again in a repair: empty, or far shorter than a usual day.

    arXiv has benchmark papers every day, weekends included (fewer), so an empty arXiv day is
    always wrong, and so is one under a quarter of the median day. HF Daily Papers has no list at
    weekends, so only an empty weekday counts there.
    """
    if not counts:
        return []
    median = statistics.median(counts.values())
    out = []
    for day, n in sorted(counts.items()):
        if name == "arxiv" and (n == 0 or n < median / 4):
            out.append(day)
        elif name != "arxiv" and n == 0 and day.weekday() < 5:
            out.append(day)
    return out


# ---------------------------------------------------------------- arXiv
ARXIV_CATS = ["cs.AI", "cs.CL", "cs.LG", "cs.SE", "cs.MA", "cs.CV", "cs.RO", "cs.CR", "cs.IR", "cs.HC", "cs.CY", "cs.DB", "stat.ML", "q-bio.QM", "q-fin.GN", "physics.med-ph", "econ.GN"]
ATOM = "{http://www.w3.org/2005/Atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"
ARXIV_PAGE = 200


def arxiv(day: dt.date) -> tuple[list[dict], dict]:
    cats = " OR ".join(f"cat:{c}" for c in ARXIV_CATS)
    words = "ti:benchmark OR ti:bench OR ti:arena OR ti:gym OR ti:testbed OR ti:leaderboard OR ti:\"evaluation suite\" OR " \
            "(abs:benchmark AND (abs:agent OR abs:agents OR abs:agentic))"
    d = day.strftime("%Y%m%d")
    query = f"({cats}) AND ({words}) AND submittedDate:[{d}0000 TO {d}2359]"
    out, start, total, calls = [], 0, 0, 0
    while True:
        url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            {"search_query": query, "start": start, "max_results": ARXIV_PAGE, "sortBy": "submittedDate"})
        root = ET.fromstring(common.fetch(url, timeout=90))
        calls += 1
        time.sleep(3.1)                       # arXiv asks for one request every three seconds
        entries = root.findall(ATOM + "entry")
        total = int(root.findtext(OPENSEARCH + "totalResults") or 0)
        for e in entries:
            aid = re.sub(r"v\d+$", "", (e.findtext(ATOM + "id") or "").rsplit("/abs/", 1)[-1])
            if not aid:
                continue
            links = [l.get("href") for l in e.findall(ATOM + "link") if l.get("title") == "pdf"]
            out.append(record("arXiv API", e.findtext(ATOM + "title"), f"https://arxiv.org/abs/{aid}",
                              e.findtext(ATOM + "summary"), e.findtext(ATOM + "published"),
                              [a.findtext(ATOM + "name") for a in e.findall(ATOM + "author")], links=links,
                              tags=[c.get("term") for c in e.findall(ATOM + "category")][:6]))
        start += len(entries)
        if start >= total:
            break
        if not entries:                       # the API sometimes answers a page with nothing: not the end
            raise FetchError(url, None, f"empty page at {start} of {total}")
        if calls >= 20:
            raise FetchError(url, None, f"stopped after {calls} pages at {start} of {total}")
    return out, {"total": total, "got": len(out)}


# ---------------------------------------------------------------- Hugging Face

def hf_headers() -> dict:
    tok = os.environ.get("HF_TOKEN")
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def hf_papers(day: dt.date) -> tuple[list[dict], dict]:
    out, papers = [], []
    for page in range(5):                     # at most 100 a page (a larger limit is refused); `p` is the page
        rows = common.fetch_json(f"https://huggingface.co/api/daily_papers?date={day.isoformat()}&limit=100&p={page}",
                                 headers=hf_headers())
        time.sleep(1.0)
        papers += rows
        if len(rows) < 100:
            break
    for item in papers:
        p = item.get("paper") or {}
        pid = p.get("id")
        if not pid:
            continue
        links = [f"https://arxiv.org/abs/{pid}", p.get("githubRepo"), p.get("projectPage")]
        out.append(record("HF Daily Papers", p.get("title"), f"https://huggingface.co/papers/{pid}", p.get("summary"),
                          p.get("publishedAt"), [a.get("name") for a in p.get("authors") or []],
                          links=links, metrics={"upvotes": p.get("upvotes") or 0}))
    return out, {"total": len(papers), "got": len(out)}


HF_DATASETS_LIMIT = 1000


def hf_datasets(since: dt.date) -> tuple[list[dict], dict]:
    unique, capped = {}, []
    for query in ("bench", "eval", "testbed"):
        url = "https://huggingface.co/api/datasets?" + urllib.parse.urlencode(
            {"search": query, "sort": "createdAt", "direction": -1, "limit": HF_DATASETS_LIMIT, "full": "true"})
        for _ in range(5):
            headers = {}
            batch = common.fetch_json(url, headers=hf_headers(), timeout=120, response_headers=headers)
            unique.update((d["id"], d) for d in batch)
            if not batch or (batch[-1].get("createdAt") or "9999")[:10] < since.isoformat():
                break
            nxt = re.search(r'<(https://huggingface\.co/api/datasets\?[^>]+)>;\s*rel="next"', headers.get("link", ""))
            if not nxt:
                if len(batch) >= HF_DATASETS_LIMIT:
                    capped.append(query)
                break
            url = nxt[1]
        else:
            capped.append(query)
    rows = list(unique.values())
    out, in_window = [], 0
    for d in rows:
        created = (d.get("createdAt") or "")[:10]
        if created and created < since.isoformat():
            continue
        in_window += 1
        tags = d.get("tags") or []
        arx = [t.split(":", 1)[1] for t in tags if t.startswith("arxiv:")]
        likes = d.get("likes") or 0
        if not arx and likes < 3 and not AGENT_ABS_RE.search(d.get("description") or ""):             # most new *bench* datasets are personal copies
            continue
        card = (d.get("cardData") or {}).get("pretty_name") or ""
        desc = d.get("description") or card
        out.append(record("HF Datasets", d["id"], f"https://huggingface.co/datasets/{d['id']}", desc, d.get("createdAt"),
                          links=[f"https://arxiv.org/abs/{a}" for a in arx],
                          metrics={"likes": likes, "downloads": d.get("downloads") or 0}))
    oldest = min(((d.get("createdAt") or "")[:10] for d in rows if d.get("createdAt")), default=None)
    truncated = bool(capped)
    return out, {"returned": len(rows), "in_window": in_window, "oldest": oldest, "truncated": truncated, "capped": capped}


# ---------------------------------------------------------------- GitHub
GITHUB_QUERIES = [
    "topic:agent-evaluation", "topic:llm-benchmark", "topic:agent-benchmark",
    "topic:evaluation topic:llm", "topic:llm-evaluation",
    "bench in:name", "benchmark in:name,description", "topic:benchmark", "topic:benchmarks",
]
GITHUB_PAGES = 3


def github(since: dt.date) -> tuple[list[dict], dict]:
    headers = common.github_headers()
    seen, out, queries, errors = set(), [], {}, []
    for q in GITHUB_QUERIES:
        stars = " stars:>=3" if q in ("topic:benchmark", "topic:benchmarks") or not q.startswith("topic:") else ""
        info = {"total": None, "got": 0, "incomplete": False}
        for page in range(1, GITHUB_PAGES + 1):
            url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
                {"q": f"{q} created:>={since.isoformat()}{stars}", "sort": "stars", "per_page": 100, "page": page})
            try:
                body = common.fetch_json(url, headers=headers)
            except FetchError as err:         # one query failing (403 rate limit) does not stop the others
                errors.append(f"{q} p{page}: {err.status or err.note}")
                time.sleep(2.5)
                break
            time.sleep(2.5 if "Authorization" in headers else 6.5)
            items = body.get("items") or []
            info["total"] = body.get("total_count")
            info["incomplete"] = info["incomplete"] or bool(body.get("incomplete_results"))
            info["got"] += len(items)
            for r in items:
                if r["full_name"] in seen or r.get("fork"):
                    continue
                seen.add(r["full_name"])
                topics = r.get("topics") or []
                summary = (r.get("description") or "") + (" Topics: " + ", ".join(topics) if topics else "")
                out.append(record("GitHub search", r["full_name"], r["html_url"], summary, r.get("created_at"),
                                  orgs=[r["owner"]["login"]], links=[r.get("homepage")],
                                  metrics={"stars": r.get("stargazers_count") or 0}, tags=topics[:8]))
            if len(items) < 100:
                break
        info["capped"] = bool(info["total"] and info["total"] > info["got"])
        queries[q] = info
    if errors and not any(q["got"] for q in queries.values()):
        raise FetchError("https://api.github.com/search/repositories", None, "; ".join(errors[:3]))
    return out, {"queries": queries, "errors": errors}


# ---------------------------------------------------------------- blogs
FEEDS = {
    "OpenAI": "https://openai.com/news/rss.xml",
    "Anthropic": "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_anthropic_news.xml",
    "Anthropic research": "https://raw.githubusercontent.com/Olshansk/rss-feeds/main/feeds/feed_anthropic_research.xml",
    "Google Research": "https://research.google/blog/rss/",
    "Hugging Face": "https://huggingface.co/blog/feed.xml",
    "METR": "https://metr.org/feed.xml",
    "Ai2": "https://allenai.org/rss.xml",
    "Microsoft Research": "https://www.microsoft.com/en-us/research/feed/",
    "Apple ML": "https://machinelearning.apple.com/rss.xml",
    "BAIR": "https://bair.berkeley.edu/blog/feed.xml",
    "Stanford CRFM": "https://crfm.stanford.edu/feed.xml",
    "Together AI": "https://www.together.ai/blog/rss.xml",
    "Epoch AI": "https://epochai.substack.com/feed",
    "Mistral": "https://mistral.ai/rss.xml",
    "Qwen": "https://qwenlm.github.io/blog/index.xml",
    "NVIDIA": "https://blogs.nvidia.com/feed/",
    "Latent Space": "https://www.latent.space/feed",
}
BLOG_RE = re.compile(r"bench|\bevals?\b|evaluation|leaderboard|\barena\b|testbed|\bgym\b", re.I)


def _date(text: str | None) -> str | None:
    if not text:
        return None
    text = text.strip()
    try:
        return email.utils.parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else None


def _atom_link(e) -> str:
    """The `alternate` link of an Atom entry (the post itself), else the first one."""
    links = e.findall(f"{ATOM}link")
    for el in links:
        if el.get("rel") in (None, "alternate") and el.get("href"):
            return el.get("href")
    return links[0].get("href", "") if links else ""


def parse_feed(body: bytes) -> list[dict]:
    """RSS or Atom -> [{title, link, summary, day}]."""
    root = ET.fromstring(body)
    posts = []
    for e in root.findall(".//item") + root.findall(f".//{ATOM}entry"):
        title = e.findtext("title") or e.findtext(f"{ATOM}title") or ""
        link = (e.findtext("link") or "").strip() or _atom_link(e)
        desc = re.sub(r"<[^>]+>", " ", e.findtext("description") or e.findtext(f"{ATOM}summary")
                      or e.findtext(f"{ATOM}content") or "")
        day = _date(e.findtext("pubDate") or e.findtext(f"{ATOM}published") or e.findtext(f"{ATOM}updated")
                    or e.findtext("{http://purl.org/dc/elements/1.1/}date"))
        posts.append({"title": title, "link": link.strip(), "summary": desc, "day": day})
    return posts


def blogs(since: dt.date) -> tuple[list[dict], dict]:
    out, feeds = [], {}
    for org, url in FEEDS.items():
        try:
            try:
                body = common.fetch(url, tries=2, timeout=30)
            except http.client.HTTPException:     # a body cut off mid-way (seen on the 4.8 MB OpenAI feed): once more
                time.sleep(5)
                body = common.fetch(url, tries=2, timeout=30)
            posts = parse_feed(body)
        except Exception as err:  # noqa: BLE001  one broken feed (cut-off body, not XML) does not stop the others
            note = (f"{err.status or err.note}" if isinstance(err, FetchError) else
                    f"not XML: {str(err)[:60]}" if isinstance(err, ET.ParseError) else f"{type(err).__name__}: {str(err)[:60]}")
            feeds[org] = {"ok": False, "note": note}
            warn(f"  blogs: {org} FAILED {note}")
            continue
        days = [p["day"] for p in posts if p["day"]]
        info = {"ok": True, "posts": len(posts), "newest": max(days) if days else None, "in_window": 0, "matched": 0}
        for p in posts:
            if not p["day"] or p["day"] < since.isoformat() or not p["link"]:
                continue
            info["in_window"] += 1
            if not BLOG_RE.search(p["title"] + " " + p["summary"][:600]):
                continue
            rec = record(f"Blog: {org}", p["title"], p["link"], p["summary"], p["day"], orgs=[org])
            if "benchmark" not in rec["categories"]:      # passed the evaluation-word filter above
                rec["categories"].insert(0, "benchmark")
            out.append(rec)
            info["matched"] += 1
        feeds[org] = info
    if not any(f["ok"] for f in feeds.values()):
        raise FetchError("blog feeds", None, "no feed could be read")
    return out, {"feeds": feeds}


# ---------------------------------------------------------------- running

def run_days(name: str, fn, days: list[dt.date]) -> dict:
    """Per-day connector: fetch each day, replace the stored file only when not smaller."""
    stat = {"days": len(days), "fetched": 0, "written": 0, "replaced": 0, "new_files": 0, "kept_older": 0,
            "failed": 0, "errors": [], "per_day": {}}
    for day in days:
        stored = read_day(name, day)
        try:
            items, info = fn(day)
        except Exception as err:  # noqa: BLE001  a bad day (cut-off body, odd XML) does not stop the next ones
            note = f"{type(err).__name__}: {str(err)[:120]}"
            stat["failed"] += 1
            stat["errors"].append(f"{day}: {note}")
            warn(f"  {name} {day}: FAILED {note}")
            continue
        keep = [r for r in items if can_pass(r)]
        stat["fetched"] += len(items)
        old = None if stored is None else len(stored)
        line = f"  {name} {day}: {len(items)} fetched, {len(keep)} kept"
        # A broader query may return more items while silently dropping older IDs.
        # Retain previously observed URLs on every overlap, including partial responses.
        seen_urls = {r["url"] for r in keep}
        prior_urls = {r["url"] for r in stored or []}
        if should_replace(old, len(keep)) or seen_urls - prior_urls:
            keep.extend(r for r in stored or [] if r["url"] not in seen_urls)
            write_day(name, day, keep)
            stat["written"] += len(keep)
            stat["new_files" if old is None else "replaced"] += 1
            line += " (new file)" if old is None else f" (stored had {old})"
        else:
            stat["kept_older"] += 1
            line += f"; stored file has {old}, kept"
        if info.get("total") is not None and info.get("got") is not None and info["got"] < info["total"]:
            line += f"; only {info['got']} of {info['total']}"
        stat["per_day"][day.isoformat()] = {"fetched": len(items), "kept": len(keep), "stored": old, **info}
        say(line)
    return stat


def run_window(name: str, fn, since: dt.date, today: dt.date, backfill: bool) -> dict:
    """Window connector: add what no earlier file has, merged into the day file, never shrinking it."""
    try:
        items, info = fn(since)
    except (FetchError, ET.ParseError, ValueError) as err:
        note = str(err)[:160]
        warn(f"  {name}: FAILED {note}")
        return {"fetched": 0, "written": 0, "failed": 1, "errors": [note]}
    keep = [r for r in items if can_pass(r)]
    known = set()
    folder = OUT / name
    for f in folder.glob("*.json") if folder.exists() else []:
        try:
            known.update(r["url"] for r in json.loads(f.read_text())["evidence_items"])
        except (ValueError, KeyError):
            warn(f"  {name}: {f.name} not readable; ignored")
    fresh, seen = [], set()
    for r in keep:
        if r["url"] not in known and r["url"] not in seen:
            seen.add(r["url"])
            fresh.append(r)
    if name in discovery.CATALOGS or name == "acl":
        # Bound the initial screen backlog. Revisit the full catalogue on each run.
        info["deferred"] = max(0, len(fresh)-25)
        fresh = fresh[:25]
    by_day: dict[str, list] = {}
    for r in fresh:
        d = (r.get("published_at") or "")[:10] if backfill else today.isoformat()
        d = max(d or today.isoformat(), since.isoformat())
        by_day.setdefault(d, []).append(r)
    for d, rs in sorted(by_day.items()):
        day = dt.date.fromisoformat(d)
        write_day(name, day, (read_day(name, day) or []) + rs)
    say(f"  {name}: {len(items)} fetched in the window, {len(keep)} pass the filter, "
        f"{len(fresh)} not seen before and written, over {len(by_day)} day file(s)")
    errors = info.pop("errors", None) or []
    return {"fetched": len(items), "passed": len(keep), "written": len(fresh), "failed": 0,
            "errors": errors, **info}


def plan_days(name: str, today: dt.date, recent: int, repair: str | None) -> list[dt.date]:
    """The last `recent` days, every day since START with no file, and in a repair the suspicious
    ones (`short`) or every day (`all`; safe, since a refetch never replaces a longer file)."""
    if repair == "all":
        return [START + dt.timedelta(days=i) for i in range((today - START).days + 1)]
    all_days = [START + dt.timedelta(days=i) for i in range((today - START).days + 1)]
    want = {d for d in all_days if d > today - dt.timedelta(days=recent)}
    counts = {}
    for d in all_days:
        stored = read_day(name, d)
        if stored is None:
            want.add(d)
        else:
            counts[d] = len(stored)
    if repair:
        # Leave the recent days out of the median: they may still be filling.
        old = {d: n for d, n in counts.items() if d <= today - dt.timedelta(days=recent)}
        want.update(suspicious_days(old, name))
    return sorted(want)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                 epilog="Connectors: " + ", ".join(CONNECTORS))
    ap.add_argument("--only", default=",".join(CONNECTORS), help="comma-separated connectors")
    ap.add_argument("--recent", type=int, default=RECENT, help=f"per-day connectors: days always fetched again (default {RECENT})")
    ap.add_argument("--repair", nargs="?", const="short", choices=("short", "all"),
                    help="per-day connectors: also refetch the empty or short days since START (`all`: every day)")
    ap.add_argument("--days", type=int, default=0,
                    help="window connectors: backfill the last N days, dating each item by its creation day")
    args = ap.parse_args(argv)
    common.load_env()
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    unknown = only - set(CONNECTORS)
    if unknown:
        ap.error(f"unknown connector(s): {', '.join(sorted(unknown))}")
    today = common.today()
    backfill = args.days > 2
    since = today - dt.timedelta(days=max(args.days, 1) - 1)
    result: dict = {"attempted": 0, "ok": 0, "failed": 0, "connectors": {}}

    def done(name: str, stat: dict, worked: bool) -> None:
        result["attempted"] += 1
        result["ok" if worked else "failed"] += 1
        result["connectors"][name] = stat

    def guarded(name: str, call):
        """Anything unexpected in one connector is reported; the others still run."""
        try:
            return call()
        except Exception as err:  # noqa: BLE001
            note = f"{type(err).__name__}: {str(err)[:140]}"
            warn(f"  {name}: FAILED {note}")
            return {"fetched": 0, "written": 0, "failed": 1, "errors": [note]}

    per_day = []
    if "arxiv" in only:
        per_day.append(("arxiv", arxiv))
    if "hf" in only:
        per_day.append(("hf_papers", hf_papers))
    for name, fn in per_day:
        days = plan_days(name, today, args.recent, args.repair)
        say(f"{name}: {len(days)} day(s) to fetch ({days[0]} .. {days[-1]})" if days else f"{name}: nothing due")
        stat = guarded(name, lambda: run_days(name, fn, days))
        stat.pop("per_day", None) if len(days) > 14 else None      # keep the RESULT line readable
        done(name, stat, stat.get("failed", 0) < max(1, len(days)))

    windows = []
    if "hf" in only:
        windows.append(("hf_datasets", hf_datasets, min(since, today - dt.timedelta(days=30))))
    if "github" in only:
        windows.append(("github", github, today - dt.timedelta(days=30)))
    if "blogs" in only:
        windows.append(("blogs", blogs, min(since, today - dt.timedelta(days=7))))
    for source in discovery.NAMES:
        if source in only:
            windows.append((source, lambda start, key=source: discovery.collect(key, start, today, record),
                            min(since, today - dt.timedelta(days=7))))
    for name, fn, start in windows:
        stat = guarded(name, lambda: run_window(name, fn, start, today, backfill))
        done(name, stat, not stat.get("failed"))

    for name, stat in result["connectors"].items():
        stat["failed"] = stat.get("failed", 0)
    say("RESULT " + json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
