"""Read the team's Adapter List and discover adapter pull requests on GitHub.

    python3 -m bp.collect.adapter                # sheets every run; pull requests when due
    python3 -m bp.collect.adapter --offline      # use the CSVs and PR cache on disk, no network
    python3 -m bp.collect.adapter --refresh-prs  # re-read every pull request now

The sheet is READ-ONLY for us. It is only ever read with an HTTP GET of its public CSV export
(and of its public HTML view, to recover hyperlinks that the CSV shows only as display text).
Nothing here can modify it.

Read "Adapter list v2.0" and "Adapter List v1.0" via CSV export by gid to preserve
column types. Fall back to gviz by sheet name.

Columns are found by header name, never by position. A missing expected header stops the stage with a
clear message and exit code 2. Columns that name people (reviewer, contributor/translator, Terminal
Bench reviewer/contributor) and free-text notes are not kept; URLs found in the priority notes are kept
as `notes_links` (they point at papers and repositories and help matching).

Pull requests: every github.com/<owner>/<repo>/pull/<n> URL in the "Harbor PR" cell is read from the
GitHub API. Cached in data/raw/adapter_list/prs.json; merged or closed ones are re-read at most weekly,
open ones at most daily.

With a GitHub token, also follow additions to the three adapter trees, including
PRs absent from the sheet. Store only public identifiers and review states in
data/state/adapter_prs.jsonl. The sheet remains a separate snapshot in adapter.json.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import io
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote

from bp import common
from bp.common import FetchError, say, warn

SHEET_ID = "1mJbiASPm32DDNzEnV6eDGwpEf3FlMUe5dhkZmFjjSoo"
BASE = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"
# (short label, sheet name, gid)
SHEETS = [("v2.0", "Adapter list v2.0", "621022018"), ("v1.0", "Adapter List v1.0", "0")]
RAW = common.RAW / "adapter_list"
PRS = RAW / "prs.json"
ROOTS = {"harbor-framework/harbor": "adapters", "harbor-framework/adapters": "src", "harbor-index/adapters": "src"}

# kept field -> accepted header names (compared after collapsing spaces, case-insensitive)
HEADERS = {
    "name": ["Name"],
    "link": ["Benchmark Link"],
    "domain": ["Benchmark Domain"],
    "description": ["Benchmark Description"],
    "priority": ["Priority"],
    "saturated": ["Saturated"],
    "mode": ["Agentic"],
    "include": ["Include for paper"],
    "status": ["Harbor Status"],
    "pr": ["Harbor PR"],
    "notes": ["Priority Notes (and citations / github stars)", "Priority Notes"],
}
OPTIONAL = {"notes"}
MODE = {"agentic": "agentic", "modified-agentic": "modified", "non-agentic": "non"}
DESC_MAX = 300
PR_RE = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")
URL_RE = re.compile(r"https?://[^\s,;)\]\"'<>]+")


class SheetError(Exception):
    pass


def hnorm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


# ------------------------------------------------------------------ the sheet

def download(label: str, name: str, gid: str, offline: bool) -> str:
    """CSV text of one sheet; saved under data/raw/adapter_list/. Falls back to gviz, then to the copy on disk."""
    path = RAW / f"sheet_{label}.csv"
    if not offline:
        urls = [f"{BASE}/export?format=csv&gid={gid}",
                f"{BASE}/gviz/tq?tqx=out:csv&sheet={name.replace(' ', '%20')}"]
        for url in urls:
            try:
                text = common.fetch_text(url, timeout=60)
                if text.strip() and "<html" not in text[:500].lower():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text)
                    return text
            except FetchError as err:
                warn(f"adapter: {name}: {err}")
    if path.exists():
        warn(f"adapter: {name}: using the copy on disk from {dt.date.fromtimestamp(path.stat().st_mtime)}")
        return path.read_text()
    raise SheetError(f"could not read sheet {name!r} and there is no copy on disk")


def hyperlinks(label: str, gid: str, offline: bool) -> dict[int, list[str]]:
    """Sheet row number -> hyperlink targets in that row, from the public HTML view. Empty when unavailable."""
    path = RAW / f"sheet_{label}.html"
    text = ""
    if not offline:
        try:
            text = common.fetch_text(f"{BASE}/htmlview/sheet?headers=false&gid={gid}", timeout=90)
            path.write_text(text)
        except FetchError as err:
            warn(f"adapter: html view {label}: {err}")
    if not text and path.exists():
        text = path.read_text()
    out: dict[int, list[str]] = {}
    for m in re.finditer(r'<th id="\d+R(\d+)"[^>]*>.*?</th>(.*?)</tr>', text, re.S):
        row = int(m.group(1)) + 1
        hrefs = []
        for h in re.findall(r'href="([^"]+)"', m.group(2)):
            h = html.unescape(h)
            q = re.match(r"https://www\.google\.com/url\?q=([^&]+)", h)
            if q:
                h = unquote(q.group(1))
            hrefs.append(h)
        if hrefs:
            out[row] = hrefs
    return out


def columns(header: list[str], sheet: str) -> dict[str, int]:
    """Kept field -> column index, by header name. Raises SheetError naming every missing header."""
    found: dict[str, int] = {}
    normed = [hnorm(h) for h in header]
    for field, names in HEADERS.items():
        for n in names:
            if hnorm(n) in normed:
                found[field] = normed.index(hnorm(n))
                break
    # "Adapter list v2.0" has an empty first header cell above the names.
    if "name" not in found and normed and normed[0] == "":
        found["name"] = 0
    missing = [HEADERS[f][0] for f in HEADERS if f not in found and f not in OPTIONAL]
    if missing:
        raise SheetError(f"sheet {sheet!r}: expected header(s) missing: {', '.join(missing)}. "
                         f"Header row is: {header}")
    return found


def tidy_rows(label: str, text: str, links: dict[int, list[str]]) -> tuple[list[dict], list[str]]:
    grid = list(csv.reader(io.StringIO(text)))
    if not grid:
        raise SheetError(f"sheet {label}: empty")
    col = columns(grid[0], label)
    rows = []
    for i, cells in enumerate(grid[1:], start=2):        # sheet row number (header is row 1)
        get = lambda f: (cells[col[f]].strip() if f in col and col[f] < len(cells) else "")  # noqa: E731
        name = get("name")
        if not name:
            continue
        raw = {f: get(f) for f in HEADERS}
        # A row filled with its own name in every column (TRAIL) carries no labels.
        for f in raw:
            if f != "name" and raw[f] == name:
                raw[f] = ""
        row_links = links.get(i, [])
        link = raw["link"] if raw["link"].startswith("http") else ""
        if not link and raw["link"]:
            # the cell shows text; take its hyperlink from the HTML view, or a bare domain/path
            link = next((u for u in row_links if not PR_RE.match(u) and "github.com/harbor-framework" not in u
                         and "laude-institute" not in u), "")
            if not link and re.match(r"^[\w.-]+\.[a-z]{2,}/\S+$", raw["link"]):
                link = "https://" + raw["link"]
        pr_cell = raw["pr"]
        pr_urls = [u.rstrip(".") for u in URL_RE.findall(pr_cell)]
        prs = list(dict.fromkeys("https://github.com/{}/{}/pull/{}".format(*m.groups())
                                 for m in map(PR_RE.match, pr_urls) if m))
        other = [u for u in pr_urls if not PR_RE.match(u)]
        notes_links = sorted(set(u.rstrip(".") for u in URL_RE.findall(raw["notes"])))
        desc = re.sub(r"\s+", " ", raw["description"])
        rows.append({
            "sheet": label, "row": i, "name": name, "link": link,
            "domain": raw["domain"], "description": desc[:DESC_MAX] + ("..." if len(desc) > DESC_MAX else ""),
            "mode": MODE.get(raw["mode"].lower()), "priority": raw["priority"], "saturated": raw["saturated"],
            "include": raw["include"], "status": raw["status"],
            "pr": prs[0] if prs else "", "prs": prs, "pr_other_links": other, "notes_links": notes_links,
        })
    if not rows:
        raise SheetError(f"sheet {label}: no benchmark rows")
    return rows, [grid[0][j] for j in sorted(set(col.values()))]


# ------------------------------------------------------------------ pull requests

PULLS = """
query($owner: String!, $repo: String!, $after: String) {
  repository(owner: $owner, name: $repo) {
    pullRequests(first: 100, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id url state isDraft title body updatedAt mergedAt closedAt
        files(first: 24) { pageInfo { hasNextPage endCursor } nodes { path changeType } }
      }
    }
  }
}
"""


MORE_FILES = """
query($id: ID!, $after: String!) {
  node(id: $id) {
    ... on PullRequest {
      files(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { path changeType } }
    }
  }
}
"""


def query_github(query: str, **variables) -> dict:
    endpoint = "https://api.github.com/graphql"
    response = common.fetch_json(endpoint, headers={**common.github_headers(), "Content-Type": "application/json"},
                                 data=json.dumps({"query": query, "variables": variables}).encode())
    if response.get("errors"):
        raise FetchError(endpoint, None, response["errors"][0]["message"])
    return response["data"]


def canonical(url: str) -> str:
    return url.replace("github.com/laude-institute/harbor/", "github.com/harbor-framework/harbor/")


def adapter_pr(repo: str, node: dict) -> dict | None:
    """Identify a new adapter by files it adds, excluding routine fixes and shared tooling."""
    title = node["title"].strip()
    declared = re.match(r"(?i)^(?:\[[^]]+\]\s*)?adapter\s*:", title)
    added = defaultdict(set)
    for change in node["files"]["nodes"]:
        parts = change["path"].split("/")
        if len(parts) == 3 and parts[0] == ROOTS[repo] and change["changeType"] == "ADDED":
            added[parts[1]].add(parts[2])
    roots = [name for name, files in added.items()
             if files & {"adapter.py", "run_adapter.py"}
             or "README.md" in files and files & {"adapter_metadata.json", "pyproject.toml"}
             or declared and ("README.md" in files or any(f.startswith("run_") for f in files))]
    if len(roots) != 1:
        return None
    slug = roots[0]
    if common.norm(slug) not in common.norm(title) and not re.search(r"(?i)\badapt(?:ing|er)?\b", title):
        return None
    row = {"url": node["url"], "slug": slug, "state": node["state"].lower(),
           "draft": node["isDraft"], "updated_at": node["updatedAt"]}
    if node["mergedAt"]:
        row["merged_at"] = node["mergedAt"]
    elif node.get("closedAt"):
        row["closed_at"] = node["closedAt"]
    if re.search(r"(?i)\bwip\b", title):
        row["wip"] = True
    if re.match(r"(?i)\[migrated to ", title):
        row["migrated"] = True
    papers = re.findall(r"arxiv(?:\.org/(?:abs|pdf)/|:\s*|\s+)(\d{4}\.\d{4,5})", node["body"], re.I)
    if papers:
        row["papers"] = sorted(set(papers))
    # Keep public benchmark identifiers, never the PR body or contributor details.
    pool_ids = re.findall(r"\bbp-\d{6}\b", node["body"])
    if pool_ids:
        row["pool_ids"] = sorted(set(pool_ids))
    repos = {r.lower().rstrip(".").removesuffix(".git")
             for r in re.findall(r"github\.com/([\w.-]+/[\w.-]+)", node["body"], re.I)
             if common.norm(r.split("/")[-1].removesuffix(".git")) == common.norm(slug)}
    if repos:
        row["repos"] = sorted(repos)
    refs = {canonical(f"https://github.com/{name}/pull/{number}") for name, number in
            re.findall(r"([\w.-]+/[\w.-]+)(?:/pull/|#)(\d+)\b", node["body"])
            if name in ROOTS or name == "laude-institute/harbor"}
    refs.discard(row["url"])
    if refs:
        row["refs"] = sorted(refs)
    return row


def refresh_inventory(force: bool, state: Path = common.STATE) -> dict:
    """Page by last activity. Advance each repository only after its scan completes."""
    path = state / "adapter_prs.jsonl"
    inventory = common.by_id(common.read_jsonl(path), "url")
    fresh = {}
    for repo in ROOTS:
        prefix = f"https://github.com/{repo}/"
        since = "" if force else max((r["updated_at"] for u, r in inventory.items() if u.startswith(prefix)), default="")
        owner, name = repo.split("/")
        variables = {"owner": owner, "repo": name}
        updates = {}
        try:
            while True:
                page = query_github(PULLS, **variables)["repository"]["pullRequests"]
                for node in page["nodes"]:
                    if node["updatedAt"] < since:
                        continue
                    files = node["files"]
                    # The framework also has large PRs that only touch its runner or website.
                    relevant = (name == "adapters" or "adapt" in node["title"].lower()
                                or any(f["path"].startswith(ROOTS[repo] + "/") for f in files["nodes"]))
                    while relevant and files["pageInfo"]["hasNextPage"]:
                        files = query_github(MORE_FILES, id=node["id"], after=files["pageInfo"]["endCursor"])["node"]["files"]
                        node["files"]["nodes"].extend(files["nodes"])
                    updates[node["url"]] = adapter_pr(repo, node)
                if not page["pageInfo"]["hasNextPage"] or page["nodes"][-1]["updatedAt"] < since:
                    break
                variables["after"] = page["pageInfo"]["endCursor"]
        except FetchError as err:
            warn(f"adapter: keeping previous {repo} pull requests: {err}")
            continue
        for url, pr in updates.items():
            if pr:
                inventory[url] = pr
            else:
                inventory.pop(url, None)
        fresh.update({u: r for u, r in inventory.items() if u.startswith(prefix)})
    common.write_jsonl(path, list(inventory.values()), key="url")
    return fresh


def pr_due(entry: dict | None, today: dt.date) -> bool:
    if not entry or not entry.get("checked"):
        return True
    age = (today - dt.date.fromisoformat(entry["checked"][:10])).days
    return age >= (7 if entry.get("state") in ("merged", "closed") else 1)


def read_pr(url: str) -> dict:
    owner, repo, n = PR_RE.match(url).groups()
    url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{n}"
    try:
        data = common.fetch_json(url, headers=common.github_headers(), timeout=30, tries=2)
    except FetchError as err:
        # An organisation can refuse a personal token on its public repositories (harbor-index/adapters
        # does): read it anonymously instead.
        if err.status != 403 or "Authorization" not in common.github_headers():
            raise
        data = common.fetch_json(url, headers={"Accept": "application/vnd.github+json"}, timeout=30, tries=2)
    state = "merged" if data.get("merged_at") else data.get("state")
    return {"state": state, "draft": bool(data.get("draft")), "merged_at": data.get("merged_at"),
            "closed_at": data.get("closed_at"), "updated_at": data.get("updated_at"),
            "title": (data.get("title") or "")[:200], "repo": data.get("base", {}).get("repo", {}).get("full_name"),
            "checked": common.today().isoformat()}


def rate_limited() -> bool:
    """True when the GitHub core rate limit is used up (a 403 can also mean a private repository)."""
    try:
        data = common.fetch_json("https://api.github.com/rate_limit", headers=common.github_headers(), timeout=20, tries=1)
        return data["resources"]["core"]["remaining"] == 0
    except (FetchError, KeyError, ValueError):
        return True


def refresh_prs(urls: list[str], cache: dict, force: bool, offline: bool) -> Counter:
    c = Counter()
    today = common.today()
    for url in urls:
        if offline or not (force or pr_due(cache.get(url), today)):
            c["cached"] += 1
            continue
        c["attempted"] += 1
        try:
            new = read_pr(url)
            cache[url] = new
            c["ok"] += 1
        except FetchError as err:
            c["failed"] += 1
            warn(f"adapter: {url}: {err}")
            if err.status in (403, 429) and rate_limited():
                warn("adapter: GitHub rate limit reached; the rest of the pull requests keep their cached state")
                offline = True
            if url not in cache or not cache[url].get("state"):
                cache[url] = {"error": f"{err.status} {err.note}"[:100], "checked": today.isoformat()}
    return c


def day(ts: str | None) -> str:
    return (ts or "")[:10]


def deciding(states: list[tuple[str, dict]]) -> tuple[str, dict] | None:
    """The pull request that best describes where the work is: a merged one, else an open one, else the latest."""
    ok = [(u, s) for u, s in states if s.get("state")]
    if not ok:
        return None
    for want in ("merged", "open"):
        hits = [x for x in ok if x[1]["state"] == want and (want == "merged" or not x[1].get("migrated"))]
        if hits:
            return max(hits, key=lambda x: (not (x[1].get("draft") or x[1].get("wip")),
                                           x[1].get("merged_at") or x[1].get("updated_at") or ""))
    return max(ok, key=lambda x: (not x[1].get("migrated"), x[1].get("updated_at") or ""))


def pr_label(url: str) -> str:
    owner, repo, n = PR_RE.match(url).groups()
    return f"pull request {owner}/{repo}#{n}"


def mismatch(status: str, prs: list[str], states: dict[str, dict]) -> str | None:
    """One plain sentence when the sheet's status and its pull requests disagree, else None."""
    known = [(u, states[u]) for u in prs if states.get(u, {}).get("state")]
    merged = [(u, s) for u, s in known if s["state"] == "merged"]
    open_ = [(u, s) for u, s in known if s["state"] == "open" and not s.get("migrated")]
    closed = [(u, s) for u, s in known if s["state"] == "closed"]
    st = status.strip()
    if known and not (open_ or merged or closed):
        return None
    if st == "Merged":
        if not prs:
            return "The sheet says Merged but lists no pull request."
        if merged or not known:
            return None
        if open_:
            u, s = open_[0]
            return f"The sheet says Merged but {pr_label(u)} is still open{' as a draft' if s.get('draft') else ''}."
        u, s = closed[-1]
        return f"The sheet says Merged but {pr_label(u)} was closed without merging on {day(s.get('closed_at') or s.get('updated_at'))}."
    if st == "Under Review":
        if not prs:
            return "The sheet says Under Review but lists no pull request."
        if merged and not open_:
            u, s = merged[-1]
            return f"The sheet says Under Review but {pr_label(u)} was merged on {day(s['merged_at'])}."
        if known and not open_ and not merged:
            u, s = closed[-1]
            return f"The sheet says Under Review but {pr_label(u)} was closed without merging on {day(s.get('closed_at') or s.get('updated_at'))}."
        return None
    if st in ("Working", "To be taken", "Not adaptable right now"):
        if merged and not open_:
            u, s = merged[-1]
            return f"The sheet says {st} but {pr_label(u)} was merged on {day(s['merged_at'])}."
        if st != "Working" and open_:
            u, s = open_[0]
            return f"The sheet says {st} but {pr_label(u)} is open."
    return None


# ------------------------------------------------------------------ main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m bp.collect.adapter", description=__doc__.split("\n")[0])
    ap.add_argument("--offline", action="store_true", help="no network: CSVs and pull-request cache on disk")
    ap.add_argument("--refresh-prs", action="store_true", help="re-read every pull request now")
    ap.add_argument("--state-dir", type=Path, default=common.STATE)
    args = ap.parse_args(argv)
    common.load_env()

    rows, headers_seen = [], {}
    failed_sheets = 0
    for label, name, gid in SHEETS:
        try:
            text = download(label, name, gid, args.offline)
            got, kept = tidy_rows(label, text, hyperlinks(label, gid, args.offline))
        except SheetError as err:
            warn(f"adapter: {err}")
            if "expected header" in str(err):
                print(f"RESULT {json.dumps({'attempted': len(SHEETS), 'ok': 0, 'failed': 1, 'error': str(err)[:300]})}")
                return 2
            failed_sheets += 1
            continue
        headers_seen[label] = kept
        rows += got
        say(f"adapter: sheet {name}: {len(got)} rows")
    if failed_sheets:
        warn("adapter: incomplete Adapter List, keeping the last complete file")
        print(f"RESULT {json.dumps({'attempted': len(SHEETS), 'ok': len(headers_seen), 'failed': failed_sheets})}")
        return 1

    cache = common.read_json(PRS, {}) or {}
    urls = sorted({u for r in rows for u in r["prs"]})
    pending = []
    inventory = {}
    if not args.offline and "Authorization" in common.github_headers():
        inventory = refresh_inventory(args.refresh_prs, args.state_dir)
    for url in urls:
        pr = inventory.get(canonical(url))
        if pr and pr["updated_at"] >= (cache.get(url, {}).get("updated_at") or ""):
            cache[url] = {**pr, "checked": common.today().isoformat()}
        else:
            pending.append(url)
    pc = refresh_prs(pending, cache, args.refresh_prs, args.offline)
    pc["cached"] += len(urls) - len(pending)
    common.write_json(PRS, cache)
    say(f"adapter: pull requests: {len(urls)} named, {pc['ok']} read, {pc['failed']} failed, {pc['cached']} from cache")

    for r in rows:
        states = [(u, cache.get(u, {})) for u in r["prs"]]
        d = deciding(states)
        if d:
            r["pr"] = d[0]
        fields = ("state", "draft", "merged_at", "updated_at", "closed_at", "wip", "migrated")
        r["pr_state"] = ({k: d[1].get(k) for k in (*fields, "title")} | {"url": d[0]}
                         if d else None)
        r["pr_states"] = [{"url": u, **{k: s.get(k) for k in fields}}
                          for u, s in states] if len(states) > 1 else []
        r["mismatch"] = mismatch(r["status"], r["prs"], cache)
        if r["mismatch"]:
            say(f"adapter: sheet PR only, {r['sheet']} row {r['row']} {r['name']}: {r['mismatch']}")

    by_sheet_status: dict[str, Counter] = {}
    for r in rows:
        by_sheet_status.setdefault(r["sheet"], Counter())[r["status"] or "(blank)"] += 1
    summary = {
        "rows": len(rows),
        "by_sheet_status": {s: dict(c.most_common()) for s, c in by_sheet_status.items()},
        "by_priority": dict(Counter(r["priority"] or "(blank)" for r in rows).most_common()),
        "by_pr_state": dict(Counter((r["pr_state"] or {}).get("state") or "none" for r in rows).most_common()),
        "pull_requests": len(urls),
        "mismatches": sum(bool(r["mismatch"]) for r in rows),
        "headers": headers_seen,
    }
    path = args.state_dir / "adapter.json"
    old = common.read_json(path, None)
    out = {"as_of": common.today().isoformat(),
           "source": f"{BASE} (CSV export, read-only)",
           "summary": summary, "rows": rows}
    if old and old.get("rows") and len(rows) < 0.5 * len(old["rows"]):
        warn(f"adapter: only {len(rows)} rows against {len(old['rows'])} before; keeping the previous file")
    else:
        common.write_json(path, out)
    res = {"attempted": len(SHEETS), "ok": len(SHEETS) - failed_sheets, "failed": failed_sheets, "rows": len(rows),
           "prs": len(urls), "prs_read": pc["ok"], "prs_failed": pc["failed"], "mismatches": summary["mismatches"]}
    print(f"RESULT {json.dumps(res)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
