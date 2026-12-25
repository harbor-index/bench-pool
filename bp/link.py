"""Where does each benchmark stand with Harbor? One answer per benchmark.

    python3 -m bp.link                       # link everything; scan up to 150 repositories that are due
    python3 -m bp.link --scan-limit 0        # no network at all
    python3 -m bp.link --scan "ATLAS-Finance" --scan bp-000420   # scan these now, even if not due
    python3 -m bp.link --state tests/fixtures/state              # run on another state directory

Reads   data/state/benchmarks.jsonl   (when missing: a stand-in built from web/data/benchmarks.json)
        data/state/adapter.json       (bp/collect/adapter.py)
        data/state/harbor.json        (bp/collect/harbor.py)
        data/state/profiles.jsonl     (optional; `harbor_format`)
        data/raw/harbor_scan/         (cached repository scans)
Writes  data/state/harbor_status.jsonl

Status, strongest first (docs/design.md): registry, hub, adapter_merged, authors_harbor,
third_party_harbor, adapter_review, adapter_working, listed, none.

Matching an Adapter List row, a registry dataset or a Hub dataset to a benchmark:
  1. by link: same GitHub repository, arXiv id, Hugging Face dataset, Harbor Hub dataset, or page
     (host and path; a bare host only when it is not a shared site such as github.com)
  2. by name: `common.norm` of the name against each benchmark's name, key and aliases
  3. by the links in the row's notes (Adapter List only)
  4. by family: versions, years and split words removed (Terminal-Bench 2.1 -> terminal); only to a
     benchmark without a parent, and only when exactly one has that family key
  When a link or name hits several benchmarks, the one whose name also matches wins, then the one
  without a parent; if that leaves several, the step is skipped.

Family: a child (`parent` set) keeps its own status. Its parent's status is added to its evidence as
family evidence and to `family_status`; it is not the child's own answer. A `port` child (a third
party's Harbor packaging) gives its parent `third_party_harbor`.

A Harbor task is a directory with
`task.toml` (sections [task], [verifier], [agent], [environment]), `instruction.md`, `environment/`
(a Dockerfile), `tests/` (test.sh) and usually `solution/` (solve.sh). The scan looks for such
directories in the git tree of the benchmark's repository and in its Hugging Face dataset file list,
and for a README or dataset card that states Harbor packaging (a link to harbor-framework/harbor,
laude-institute/harbor or harborframework.com, a `harbor run` command, or the words "Harbor format").
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.parse
from collections import Counter, defaultdict
from pathlib import Path

from bp import common
from bp.collect import adapter as adapter_list
from bp.common import FetchError, norm, say, warn

PRECEDENCE = ["registry", "hub", "adapter_merged", "authors_harbor", "third_party_harbor",
              "adapter_review", "adapter_working", "listed", "none"]
RANK = {s: i for i, s in enumerate(PRECEDENCE)}
SCAN_DIR = common.RAW / "harbor_scan"
SCAN_DAYS = 14
ERROR_RETRY_DAYS = 1
STANDIN = common.ROOT / "web" / "data" / "benchmarks.json"

# Hosts whose bare root says nothing about which benchmark a link is for.
SHARED_HOSTS = {"github.com", "huggingface.co", "arxiv.org", "openreview.net", "x.com", "twitter.com",
                "google.com", "docs.google.com", "drive.google.com", "paperswithcode.com", "llm-stats.com",
                "epoch.ai", "artificialanalysis.ai", "scale.com", "labs.scale.com", "semanticscholar.org",
                "www.semanticscholar.org", "kaggle.com", "youtube.com", "medium.com", "substack.com",
                "hub.harborframework.com", "harborframework.com", "openai.com", "anthropic.com", "deepmind.google",
                "aclanthology.org", "proceedings.neurips.cc", "dl.acm.org", "zenodo.org", "gitlab.com"}
# Repositories that are Harbor itself, never a benchmark's own.
HARBOR_REPOS = {"harbor-framework/harbor", "laude-institute/harbor", "harbor-framework/adapters",
                "harbor-index/adapters", "laude-institute/harbor-datasets"}


# ------------------------------------------------------------------ keys

def link_keys(url: str) -> set[tuple[str, str]]:
    """What a URL identifies: ("repo", "owner/name"), ("arxiv", "2611.22085"), ("hf", "owner/name"),
    ("hub", "org/name") or ("site", "host/path")."""
    url = (url or "").strip()
    if not url:
        return set()
    if not re.match(r"^[a-z]+://", url):
        url = "https://" + url
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return set()
    host = (p.hostname or "").lower().removeprefix("www.")
    parts = [x for x in p.path.split("/") if x]
    out: set[tuple[str, str]] = set()
    if host == "github.com" and len(parts) >= 2:
        repo = f"{parts[0]}/{parts[1].removesuffix('.git')}".lower()
        if repo not in HARBOR_REPOS:
            out.add(("repo", repo))
        return out
    if host in ("arxiv.org", "export.arxiv.org") and len(parts) >= 2 and parts[0] in ("abs", "pdf", "html"):
        m = re.match(r"(\d{4}\.\d{4,5})", parts[1])
        if m:
            out.add(("arxiv", m.group(1)))
        return out
    if host in ("huggingface.co", "hf.co"):
        if len(parts) >= 3 and parts[0] == "datasets":
            out.add(("hf", f"{parts[1]}/{parts[2]}".lower()))
        elif len(parts) >= 2 and parts[0] == "papers":
            m = re.match(r"(\d{4}\.\d{4,5})", parts[1])
            if m:
                out.add(("arxiv", m.group(1)))
        return out
    if host == "hub.harborframework.com" and len(parts) >= 3 and parts[0] == "datasets":
        out.add(("hub", f"{parts[1]}/{parts[2]}".lower()))
        return out
    if host.endswith("semanticscholar.org") and "arxiv" in p.path.lower():
        m = re.search(r"(\d{4}\.\d{4,5})", p.path)
        if m:
            out.add(("arxiv", m.group(1)))
            return out
    if not host:
        return out
    path = "/".join(parts).lower()
    if host == "openreview.net":
        q = urllib.parse.parse_qs(p.query).get("id")
        if q:
            out.add(("site", f"openreview.net/forum?id={q[0]}"))
        return out
    if path:
        out.add(("site", f"{host}/{path}"))
    elif host not in SHARED_HOSTS:
        out.add(("site", host))
    return out


FAMILY_DROP = re.compile(r"\([^)]*\)|\b(?:v?\d+(?:[.\-]\d+)*[a-z]?|verified|lite|mini|hard|easy|full|val|subset|split|"
                         r"diamond|private|public|sample|parity|cli|modal|all|cpu only|leaderboard|benchmark|bench)\b", re.I)


def family_key(name: str) -> str:
    """Name with versions, years, splits and subset words removed, as in the first version's build.py:
    Terminal-Bench 2.1 -> terminal, SWE-bench Verified -> swe, AIME 2025 -> aime. Different benchmarks keep
    different keys (SWE-bench Pro -> swepro)."""
    s = (name or "").replace("’", "'").replace("_", " ").replace("-", " ")
    s = re.sub(r"(?i)bench", " bench ", s)
    s = FAMILY_DROP.sub(" ", s)
    return norm(s) or norm(name)


def name_keys(b: dict) -> set[str]:
    keys = {norm(b.get("name", "")), norm(b.get("key", ""))} | {norm(a) for a in b.get("aliases") or []}
    return {k for k in keys if k}


# ------------------------------------------------------------------ benchmarks

def standin_benchmarks(path: Path = STANDIN) -> list[dict]:
    """The first version's site file mapped to the benchmark shape, until resolve writes benchmarks.jsonl."""
    items = (common.read_json(path, {}) or {}).get("items", [])
    out = []
    by_pid = {it.get("pid"): it for it in items if it.get("pid")}
    for it in items:
        if not it.get("pid"):
            continue
        links = [l for l in it.get("links") or [] if isinstance(l, dict) and l.get("url")]
        keys = set().union(*(link_keys(l["url"]) for l in links)) if links else set()
        repo = next((v for k, v in sorted(keys) if k == "repo"), None)
        hf = next((v for k, v in sorted(keys) if k == "hf"), None)
        arxiv = next((v for k, v in sorted(keys) if k == "arxiv"), None)
        if not repo or not hf:
            # A repository or dataset named after the benchmark, quoted anywhere in the item (paper checks).
            blob = json.dumps(it)
            want = {norm(it.get("name", "")), norm(it.get("key", ""))}
            if not repo:
                found = {m.lower() for m in re.findall(r"github\.com/([\w.-]+/[\w.-]+)", blob)
                         if norm(m.split("/")[1].removesuffix(".git")) in want}
                repo = found.pop() if len(found) == 1 else None
            if not hf:
                found = {m.lower() for m in re.findall(r"huggingface\.co/datasets/([\w.-]+/[\w.-]+)", blob)
                         if norm(m.split("/")[1]) in want}
                hf = found.pop() if len(found) == 1 else None
        parent = relation = None
        fam = [f for f in it.get("family") or [] if f.get("pid") in by_pid]
        if re.search(r"(?i)\bharbor\b", it.get("name", "")) and len(fam) == 1:
            parent, relation = fam[0]["pid"], "port"
        out.append({"id": it["pid"], "key": it.get("key") or norm(it.get("name", "")), "name": it.get("name", ""),
                    "aliases": [it.get("key")] if it.get("key") else [], "parent": parent, "relation": relation,
                    "links": links, "arxiv": arxiv, "repo": repo, "hf_dataset": hf})
    return out


def load_benchmarks(state: Path) -> tuple[list[dict], str]:
    path = state / "benchmarks.jsonl"
    rows = common.read_jsonl(path)
    if rows:
        return rows, str(path.relative_to(common.ROOT) if path.is_relative_to(common.ROOT) else path)
    return standin_benchmarks(), "stand-in from web/data/benchmarks.json"


def bench_link_keys(b: dict) -> set[tuple[str, str]]:
    keys: set[tuple[str, str]] = set()
    for l in b.get("links") or []:
        keys |= link_keys(l.get("url", "") if isinstance(l, dict) else str(l))
    if b.get("repo"):
        keys.add(("repo", b["repo"].lower()))
    if b.get("hf_dataset"):
        keys.add(("hf", b["hf_dataset"].lower()))
    if b.get("arxiv"):
        keys.add(("arxiv", re.sub(r"v\d+$", "", b["arxiv"])))
    return keys


class Index:
    """Benchmarks by link key, by name key and by family key."""

    def __init__(self, benchmarks: list[dict]):
        self.by_id = {b["id"]: b for b in benchmarks}
        self.link: dict[tuple, set[str]] = {}
        self.name: dict[str, set[str]] = {}
        self.family: dict[str, set[str]] = {}
        for b in benchmarks:
            for k in bench_link_keys(b):
                self.link.setdefault(k, set()).add(b["id"])
            for k in name_keys(b):
                self.name.setdefault(k, set()).add(b["id"])
            if not b.get("parent"):
                for n in {b.get("name", "")} | set(b.get("aliases") or []):
                    fk = family_key(n)
                    if fk:
                        self.family.setdefault(fk, set()).add(b["id"])

    def _pick(self, ids: set[str], name: str) -> str | None:
        if len(ids) == 1:
            return next(iter(ids))
        nk = norm(name)
        named = {i for i in ids if nk and nk in name_keys(self.by_id[i])}
        if len(named) == 1:
            return named.pop()
        pool = named or ids
        top = {i for i in pool if not self.by_id[i].get("parent")}
        if len(top) == 1:
            return top.pop()
        return None

    def hub_record(self, key: tuple[str, str]) -> str | None:
        """When several records link a Hub ID, prefer its one explicit dataset record."""
        linked = self.link.get(key, set())
        if key[0] == "hub" and len(linked) > 1:
            datasets = {bid for bid in linked if any(
                isinstance(l, dict) and l.get("kind") == "data" and key in link_keys(l["url"])
                for l in self.by_id[bid].get("links", []))}
            if len(datasets) == 1:
                return datasets.pop()
        return None

    def by_links(self, urls: list[str], name: str) -> str | None:
        ids: set[str] = set()
        for u in urls:
            for k in link_keys(u):
                hub = self.hub_record(k)
                ids |= {hub} if hub else self.link.get(k, set())
        return self._pick(ids, name) if ids else None

    def by_name(self, names: list[str]) -> str | None:
        for n in names:
            ids = self.name.get(norm(n), set())
            if ids:
                got = self._pick(ids, n)
                if got:
                    return got
        return None

    def by_family(self, names: list[str]) -> str | None:
        for n in names:
            fk = family_key(n)
            # Only a name that carries a version, year or split word is matched by family: "kumo-easy"
            # -> KUMO, but not "skills" -> SkillsBench.
            if len(fk) < 4 or fk == norm(n):
                continue
            ids = self.family.get(fk, set())
            if len(ids) == 1:
                return next(iter(ids))
        return None

    def match(self, name: str, links: list[str] = (), more_names: list[str] = (), notes_links: list[str] = (),
              family: bool = True) -> tuple[str | None, str]:
        names = [name, *more_names]
        got = self.by_links(list(links), name)
        if got:
            return got, "link"
        got = self.by_name(names)
        if got:
            return got, "name"
        got = self.by_links(list(notes_links), name)
        if got:
            return got, "notes link"
        if family:
            got = self.by_family(names)
            if got:
                return got, "family"
        return None, ""


# ------------------------------------------------------------------ Adapter List rows

def row_status(row: dict) -> tuple[str, str]:
    """(status, note) for one Adapter List row. The live pull request outranks the sheet's words."""
    sheet = (row.get("status") or "").strip()
    states = row.get("pr_states") or ([{"url": row.get("pr"), **(row.get("pr_state") or {})}] if row.get("pr_state") else [])
    chosen = adapter_list.deciding([(s.get("url"), s) for s in states])
    current = chosen[1] if chosen else {}
    if current.get("state") == "merged":
        return "adapter_merged", f"pull request merged {(current.get('merged_at') or '')[:10]}".strip()
    if current.get("state") == "closed" or current.get("migrated"):
        # A separate Working claim can outlive a closed PR. A stale review or merge cannot.
        reason = "was migrated" if current.get("migrated") else "was closed without merging"
        status = "adapter_working" if sheet == "Working" else "listed"
        return status, f"sheet says {sheet or 'nothing'}; its pull request {reason}"
    if current.get("state") == "open":
        title = current.get("title") or ""
        wip = current.get("draft") or current.get("wip") or re.search(r"(?i)\bwip\b", title)
        return ("adapter_working", "pull request open, work in progress") if wip else ("adapter_review", "pull request open for review")
    if sheet == "Merged":
        return "adapter_merged", "sheet says Merged"
    if sheet == "Under Review":
        return "adapter_review", "sheet says Under Review"
    if sheet == "Working":
        return "adapter_working", "sheet says Working"
    return "listed", f"sheet says {sheet}" if sheet else "on the Adapter List"


def pr_owners(idx: Index, inventory: dict, attached: dict, *, exclusions=None) -> tuple[dict, set[str]]:
    """Return benchmark links and the URLs supported only by an adapter folder match."""
    sheet_slugs = defaultdict(set)
    for url, bids in attached.items():
        if url in inventory:
            sheet_slugs[norm(inventory[url]["slug"])].update(bids)

    pending = {}
    for url, pr in inventory.items():
        if url in attached:
            continue
        name = norm(pr["slug"])
        version = norm(re.sub(r"[-_]v(?=\d)", "-", pr["slug"]))
        matches = sheet_slugs[name] | (idx.name.get(name) or idx.name.get(version, set()))
        papers = {bid for p in pr.get("papers", []) for bid in idx.link.get(("arxiv", p), [])}
        repos = {bid for r in pr.get("repos", []) for bid in idx.link.get(("repo", r), [])}
        for bid in papers:
            bench = idx.by_id[bid]
            if name == norm((bench.get("repo") or "").split("/")[-1]) or name + "bench" in name_keys(bench):
                matches.add(bid)
        # An explicit pool ID also works when the adapter has a shorter name.
        # Conflicting papers, repositories or names still rule the link out.
        if not matches and len(pr.get("pool_ids", [])) == 1 and pr["pool_ids"][0] in idx.by_id:
            matches.add(pr["pool_ids"][0])
        if pr.get("papers") and not papers and any(idx.by_id[bid].get("arxiv") for bid in matches):
            continue
        if papers and not matches & papers:
            # A sheet alias without a paper may still identify the same upstream.
            upstream = {idx.by_id[bid]["repo"].lower() for bid in papers if idx.by_id[bid].get("repo")}
            papers.update(bid for bid in matches if not idx.by_id[bid].get("arxiv")
                          and (idx.by_id[bid].get("repo") or "").lower() in upstream)
        # A repository can disambiguate candidates. It cannot identify a split on its
        # own, and references to forks outside the catalogue carry no evidence.
        for evidence in (pr.get("pool_ids"), papers, repos):
            if evidence:
                matches.intersection_update(evidence)
        if exclusions and url in exclusions:
            matches.discard(exclusions[url])
        if len(matches) == 1 and (pr.get("pool_ids") or papers or repos):
            attached[url] = matches
        elif matches:
            pending[url] = matches

    # Only follow references within the same adapter. A PR can also cite examples
    # or dependencies, and a migration may cross more than one repository.
    references = defaultdict(set)
    eligible = pending.keys() | attached.keys()
    for url, pr in inventory.items():
        for ref in pr.get("refs", []):
            if url in eligible and ref in eligible and ref in inventory and norm(inventory[ref]["slug"]) == norm(pr["slug"]):
                references[url].add(ref)
                references[ref].add(url)
    unseen = set(pending) & references.keys()
    while unseen:
        group, todo = set(), {unseen.pop()}
        while todo:
            item = todo.pop()
            group.add(item)
            todo.update(references[item] - group)
        unseen -= group
        targets = set().union(*(attached.get(u, ()) for u in group))
        if not targets:
            continue
        for u in group & pending.keys():
            matches = pending.pop(u) & targets
            if len(matches) == 1:
                attached[u] = matches
    tentative = set()
    for url, matches in pending.items():
        if len(matches) == 1:
            tentative.add(url)
            attached[url] = matches
    return attached, tentative


def apply_adapter_prs(st: dict, state_dir: Path) -> None:
    """Project the same PR history into priority, the catalogue and the sheet view."""
    inventory = common.by_id(common.read_jsonl(state_dir / "adapter_prs.jsonl"), "url")
    idx = Index(st["benchmarks"])
    corrections = common.read_json(state_dir.parent / "adapter-links.json", {})
    rows = {(r["sheet"], r["row"]): r for r in st["adapter"].get("rows", [])}
    sheets, attached, histories = defaultdict(list), defaultdict(set), defaultdict(dict)
    exclusions = {}
    for url, entry in corrections.items():
        if "exclude" in entry:
            exclusions[url] = entry["exclude"]
            continue
        targets = {entry["id"], *entry.get("also", [])} & idx.by_id.keys()
        if targets:
            attached[url] = targets
    # Resolve cached one-to-one sheet links by the same Hub ID rule as a fresh build.
    for hs in st["harbor_status"].values():
        ref = hs.get("adapter_row")
        if not ref or hs.get("adapter_rows"):
            continue
        url = rows.get((ref["sheet"], ref["row"]), {}).get("link", "")
        for key in link_keys(url):
            target = st["harbor_status"].get(idx.hub_record(key))
            if target and not target.get("adapter_row"):
                target["adapter_row"], hs["adapter_row"] = ref, None
    for bid, hs in st["harbor_status"].items():
        for ref in hs.get("adapter_rows") or [hs.get("adapter_row")]:
            if not ref or (ref["sheet"], ref["row"]) not in rows:
                continue
            row = rows[ref["sheet"], ref["row"]]
            sheets[bid].append(row)
            for raw in row.get("prs") or [row.get("pr")]:
                if not raw:
                    continue
                url = adapter_list.canonical(raw)
                if url in corrections and url in attached and bid not in attached[url]:
                    target = idx.by_id[min(attached[url])]["name"]
                    row["mismatch"] = f"The listed {adapter_list.pr_label(url)} belongs to {target}."
                    row["wrong_pr"] = url
                    continue
                attached[url].add(bid)
            for record in row.get("pr_states") or [row.get("pr_state")]:
                if record and record.get("state"):
                    url = adapter_list.canonical(record.get("url") or row["pr"])
                    for owner in attached.get(url, {bid}):
                        histories[owner][url] = {**record, "url": url}
                    if row.get("wrong_pr") == url:
                        row.update(pr="", pr_state=None, pr_states=[])
                        if hs["status"].startswith("adapter_"):
                            hs["status"] = "adapter_working" if row["status"] == "Working" else "listed"
                            hs["packaged_by"] = "team" if hs["status"] == "adapter_working" else None

    for bid, group in sheets.items():
        # The newer sheet describes current ownership. Retain both rows and their PRs.
        group.sort(key=lambda r: (r["sheet"], bool(r.get("prs")), r["row"]), reverse=True)
        first = group[0]
        hs = st["harbor_status"][bid]
        hs["adapter_row"] = {"sheet": first["sheet"], "row": first["row"]}
        if len(group) > 1 and bid not in histories and hs["status"] in ("listed", "adapter_review", "adapter_working"):
            hs["status"], _ = row_status(first)
            hs["packaged_by"] = "team" if hs["status"].startswith("adapter_") else None
        for old in group[1:]:
            old["superseded"] = True
            old["mismatch"] = None

    owners, tentative = pr_owners(idx, inventory, attached, exclusions=exclusions)
    for url, pr in inventory.items():
        for bid in owners.get(url, ()):
            old = histories[bid].get(url, {})
            if pr["updated_at"] >= (old.get("updated_at") or ""):
                histories[bid][url] = pr

    for bid, history in histories.items():
        hs = st["harbor_status"].setdefault(bid, {"id": bid, "status": "none"})
        confirmed = [(url, pr) for url, pr in history.items() if url not in tentative]
        primary, current = adapter_list.deciding(confirmed or list(history.items()))
        fields = ("url", "state", "draft", "updated_at", "merged_at", "closed_at", "slug", "wip", "migrated")
        ordered = sorted(history.values(), key=lambda p: (
            p["url"] == primary, p["url"] not in tentative, p.get("updated_at") or "", p["url"]), reverse=True)
        prs = [{k: pr[k] for k in fields if k in pr} for pr in ordered]
        for pr in prs:
            scope = corrections.get(pr["url"], {}).get("scope")
            if scope:
                pr["scope"] = scope
            if pr["url"] in tentative:
                pr["unverified"] = True
        hs["adapter_prs"] = prs
        if not confirmed:
            continue
        if sheets[bid] or (current["state"] != "closed" and not current.get("migrated")):
            working = sheets[bid] and sheets[bid][0]["status"] == "Working"
            status, _ = row_status({"pr_state": current, "status": "Working" if working else ""})
            if hs["status"].startswith("adapter_") or RANK[status] < RANK[hs["status"]]:
                hs["status"] = status
                hs["packaged_by"] = "team" if status.startswith("adapter_") else None
        for row in sheets[bid]:
            row.update(pr=primary, pr_state=prs[0], pr_states=prs if len(prs) > 1 else [])
            if not row.get("superseded") and not row.get("wrong_pr"):
                row["mismatch"] = adapter_list.mismatch(row["status"], [primary], history)


# ------------------------------------------------------------------ registry and Hub

def registry_names(name: str) -> list[str]:
    base = name.split("/", 1)[-1]
    return [base, re.sub(r"(\d)-(\d)", r"\1.\2", base)]


def hub_names(item: dict) -> list[str]:
    base = item["slug"].split("/", 1)[1]
    return list(dict.fromkeys([base, re.sub(r"(\d)-(\d)", r"\1.\2", base), item.get("title") or base]))


def hub_matches(idx, harbor):
    for h in harbor.get("hub", []):
        if isinstance(h, str):
            h = {"slug": h, "title": h.split("/", 1)[1], "links": []}
        urls = [f"https://hub.harborframework.com/datasets/{h['slug']}"] + list(h.get("links") or [])
        bid, how = idx.match(h["slug"].split("/", 1)[1], urls, more_names=hub_names(h)[1:])
        yield h, bid, how


# ------------------------------------------------------------------ scanning repositories

README_SIGNS = [
    (re.compile(r"(?i)github\.com/(?:harbor-framework|laude-institute)/harbor\b"), "links to the Harbor repository"),
    (re.compile(r"(?i)harborframework\.com"), "links to Harbor Hub"),
    (re.compile(r"(?i)\bharbor\s+(?:run|jobs\s+start|datasets?\s+download)\b"), "gives a `harbor run` command"),
    (re.compile(r"(?i)\bharbor[- ](?:rle\s+)?format\b"), "says Harbor format"),
    (re.compile(r"(?i)\b(?:packaged|distributed|released|available)\s+(?:for|in|as)\s+harbor\b"), "says packaged for Harbor"),
    (re.compile(r"(?i)\bharbor\s+task(?:s|\s+director)"), "mentions Harbor tasks"),
]


# Not enough alone: a README that only links to Harbor may just say the authors evaluated with it.
WEAK_SIGNS = {"links to the Harbor repository"}


def task_dirs(paths: list[str]) -> list[str]:
    """Directories holding a Harbor task: task.toml next to instruction.md."""
    files = set(paths)
    out = []
    for p in paths:
        if p == "task.toml" or p.endswith("/task.toml"):
            d = p[: -len("task.toml")].rstrip("/")
            if (f"{d}/instruction.md" if d else "instruction.md") in files:
                out.append(d or ".")
    return sorted(out)


def readme_signs(text: str) -> list[str]:
    return [label for rx, label in README_SIGNS if rx.search(text or "")]


def scan_github(repo: str) -> dict:
    h = common.github_headers()
    tree = common.fetch_json(f"https://api.github.com/repos/{repo}/git/trees/HEAD?recursive=1", headers=h, timeout=60, tries=2)
    paths = [x["path"] for x in tree["tree"] if x.get("type") == "blob"]
    dirs = task_dirs(paths)
    adapter = sorted({p.rsplit("/", 1)[0] for p in paths if re.search(r"(^|/)adapters/[^/]+/(adapter|run_adapter)\.py$", p)})
    readme_path = next((p for p in paths if re.fullmatch(r"(?i)readme(\.md|\.rst|\.txt)?", p)), None)
    signs = []
    if readme_path:
        try:
            text = common.fetch_text(f"https://raw.githubusercontent.com/{repo}/HEAD/{urllib.parse.quote(readme_path)}", timeout=30, tries=2)
            signs = readme_signs(text)
        except FetchError:
            if not dirs:
                raise
    if tree.get("truncated") and not dirs and not set(signs) - WEAK_SIGNS:
        raise ValueError("truncated repository tree")
    return {"files": len(paths), "truncated": bool(tree.get("truncated")), "task_dirs": len(dirs), "examples": dirs[:3],
            "adapter_dirs": adapter[:3], "readme": signs}


def scan_hf(dataset: str) -> dict:
    entries = common.fetch_json(f"https://huggingface.co/api/datasets/{dataset}/tree/main?recursive=true", timeout=60, tries=2)
    paths = [e["path"] for e in entries if e.get("type") == "file"]
    dirs = task_dirs(paths)
    signs = []
    try:
        text = common.fetch_text(f"https://huggingface.co/datasets/{dataset}/raw/main/README.md", timeout=30, tries=2)
        signs = readme_signs(text)
        if re.search(r"(?i)\btask_toml", text):
            signs.append("has a task_toml column")
    except FetchError as err:
        if not dirs and err.status != 404:
            raise
    return {"files": len(paths), "task_dirs": len(dirs), "examples": dirs[:3], "readme": signs,
            "zips": sum(p.endswith(".zip") for p in paths)}


def scan_hit(res: dict) -> str | None:
    """Plain description of what was found, or None."""
    if res.get("error"):
        return None
    if res.get("task_dirs"):
        return f"{res['task_dirs']} Harbor task directories (task.toml with instruction.md), e.g. {res['examples'][0]}"
    signs = res.get("readme") or []
    if set(signs) - WEAK_SIGNS:
        extra = ""
        if res.get("adapter_dirs"):
            extra = f"; a Harbor adapter in {res['adapter_dirs'][0]}"
        if res.get("zips"):
            extra += f"; {res['zips']} zip packs"
        return "README " + ", ".join(signs) + extra
    return None


def scan_path(kind: str, ident: str) -> Path:
    return SCAN_DIR / kind / (ident.replace("/", "__") + ".json")


def scan_due(entry: dict | None) -> bool:
    if not entry or not entry.get("checked"):
        return True
    attempt = entry.get("last_attempt") or {}
    age = (common.today() - dt.date.fromisoformat((attempt.get("at") or entry["checked"])[:10])).days
    error = entry.get("error") or attempt.get("note")
    transient = error and not error.startswith(("404", "451"))
    return age >= (ERROR_RETRY_DAYS if transient else SCAN_DAYS)


def run_scan(kind: str, ident: str) -> dict:
    try:
        res = scan_github(ident) if kind == "github" else scan_hf(ident)
        res["error"] = None
    except FetchError as err:
        res = {"error": f"{err.status or ''} {err.note}".strip()[:160]}
    except (ValueError, KeyError, TypeError) as err:
        res = {"error": f"unreadable answer: {str(err)[:120]}"}
    res["checked"] = common.today().isoformat()
    # A failed re-scan never replaces an earlier good answer; it is only stamped on it.
    res = common.keep_good(common.read_json(scan_path(kind, ident)), res, lambda r: not r.get("error"))
    common.write_json(scan_path(kind, ident), res)
    return res


def scan_targets(b: dict) -> list[tuple[str, str, bool]]:
    """(kind, id, by_authors) to scan for one benchmark."""
    out = []
    own = (b.get("repo") or "").lower()
    third = b.get("relation") == "port"
    if own and own not in HARBOR_REPOS:
        out.append(("github", own, not third))
    for k, v in sorted(bench_link_keys(b)):
        if k == "repo" and v != own and "harbor" in v.split("/")[1]:
            owner_same = own and v.split("/")[0] == own.split("/")[0]
            out.append(("github", v, bool(owner_same) and not third))
    if b.get("hf_dataset"):
        out.append(("hf", b["hf_dataset"].lower(), not third))
    return out


# ------------------------------------------------------------------ deciding

def strongest(statuses) -> str:
    return min(statuses, key=lambda s: RANK[s], default="none")


def decide(evidence: list[dict]) -> str:
    return strongest(e["status"] for e in evidence if e.get("status") and not e.get("family"))


def build(benchmarks: list[dict], adapter: dict, harbor: dict, profiles: list[dict], scans: dict[tuple, dict],
          verbose: bool = True, *, previous=None) -> tuple[list[dict], dict]:
    """The pure part: everything but downloading. `scans` maps (kind, id) -> cached scan result."""
    idx = Index(benchmarks)
    ev: dict[str, list[dict]] = {b["id"]: [] for b in benchmarks}
    rows_for: dict[str, list[tuple[str, dict]]] = {}
    stats = Counter()
    unlinked, name_only = [], []

    # Adapter List
    for row in adapter.get("rows", []):
        bid, how = idx.match(row["name"], [row.get("link", "")] + list(row.get("pr_other_links") or []),
                             notes_links=row.get("notes_links") or [])
        if not bid:
            unlinked.append(f"{row['name']} ({row['sheet']} row {row['row']})")
            continue
        stats[f"adapter_by_{how.replace(' ', '_')}"] += 1
        st, note = row_status(row)
        rows_for.setdefault(bid, []).append((st, row))
        ref = f"{row['sheet']} row {row['row']}"
        ev[bid].append({"kind": "adapter_list", "ref": ref, "status": st,
                        "note": (note if note.startswith("sheet says") else f"sheet says {row['status'] or 'nothing'}; {note}")
                        + (f"; matched by {how}" if how != "link" else "")})
        for u in row.get("prs") or []:
            s = next((x for x in (row.get("pr_states") or []) if x.get("url") == u), None) or \
                (row.get("pr_state") if row.get("pr") == u else None) or {}
            if s.get("state"):
                ev[bid].append({"kind": "pull_request", "ref": u,
                                "note": (f"merged {s['merged_at'][:10]}" if s.get("state") == "merged"
                                         else f"open{' draft' if s.get('draft') else ''}" if s.get("state") == "open"
                                         else "closed without merging") + (f"; {row['mismatch']}" if row.get("mismatch") else "")})
        if row.get("status", "").startswith("Already harbor format"):
            stats["adapter_already_harbor"] += 1

    # Harbor registry
    reg_names: dict[str, list[str]] = {}
    for r in harbor.get("registry", []):
        reg_names.setdefault(r["name"], []).append(str(r.get("version")))
    for name, versions in reg_names.items():
        bid, how = idx.match(name, [], more_names=registry_names(name)[1:])
        if not bid:
            stats["registry_unmatched"] += 1
            continue
        stats["registry_matched"] += 1
        if how != "link":
            name_only.append(f"registry {name} -> {idx.by_id[bid]['name']} ({how})")
        ev[bid].append({"kind": "registry", "ref": f"{name}@{','.join(versions)}",
                        "note": "in the Harbor registry" + (f"; matched by {how}" if how != "name" else ""), "status": "registry"})

    # Harbor Hub
    for h, bid, how in hub_matches(idx, harbor):
        if not bid:
            stats["hub_unmatched"] += 1
            continue
        stats["hub_matched"] += 1
        if how != "link":
            name_only.append(f"hub {h['slug']} -> {idx.by_id[bid]['name']} ({how})")
        ev[bid].append({"kind": "hub", "ref": h["slug"], "note": "on Harbor Hub"
                        + (f", {h['tasks']} tasks" if h.get("tasks") else "") + (f"; matched by {how}" if how != "link" else ""),
                        "status": "hub"})

    # Profiles: what the paper or README says
    for p in profiles:
        hf = p.get("harbor_format") or {}
        if p.get("id") in ev and hf.get("value") in ("authors", "third_party"):
            ev[p["id"]].append({"kind": "paper", "ref": hf.get("url") or "", "note": hf.get("quote") or f"harbor_format: {hf['value']}",
                                "status": "authors_harbor" if hf["value"] == "authors" else "third_party_harbor"})

    # Repository scans
    for b in benchmarks:
        prior = (previous or {}).get(b["id"], {}).get("evidence", [])
        for kind, ident, authors in scan_targets(b):
            ref = ("huggingface.co/datasets/" if kind == "hf" else "") + ident
            res = scans.get((kind, ident))
            hit = scan_hit(res) if res else None
            # Only a complete negative scan retires the previous finding.
            if not hit and (not res or res.get("error") or res.get("truncated")):
                hit = next((e["note"] for e in prior if e["kind"] == "repo" and not e.get("family")
                            and e["ref"] == ref), None)
                if hit:
                    stats["scan_reused"] += 1
                    hit = hit.removesuffix("; a third party's Harbor packaging")
            if hit:
                stats["scan_hits"] += 1
                ev[b["id"]].append({"kind": "repo", "ref": ref,
                                    "note": hit + ("" if authors else "; a third party's Harbor packaging"),
                                    "status": "authors_harbor" if authors else "third_party_harbor"})

    # Ports give their parent third_party_harbor
    children: dict[str, list[str]] = {}
    for b in benchmarks:
        if b.get("parent") in idx.by_id:
            children.setdefault(b["parent"], []).append(b["id"])
            if b.get("relation") == "port":
                if not any(e.get("status") == "third_party_harbor" for e in ev[b["id"]]):
                    ref = b.get("repo") or next((l.get("url") for l in b.get("links") or [] if isinstance(l, dict)), b["name"])
                    ev[b["id"]].append({"kind": "repo", "ref": ref, "note": "a third party's Harbor packaging", "status": "third_party_harbor"})
                ev[b["parent"]].append({"kind": "repo", "ref": b.get("repo") or b["name"], "child": b["id"],
                                        "note": f"a third party's Harbor packaging: {b['name']}", "status": "third_party_harbor"})

    # Own status, then family
    own = {bid: decide(e) for bid, e in ev.items()}
    out = []
    for b in benchmarks:
        bid = b["id"]
        parent = b.get("parent") if b.get("parent") in idx.by_id else None
        fam = sorted(set(([parent] if parent else []) + children.get(bid, [])))
        evidence = sorted(ev[bid], key=lambda e: (RANK[e.get("status", "none")], e["kind"], e["ref"]))
        pe = None
        if parent and own[parent] != "none":
            pe = min((e for e in ev[parent] if e.get("status") == own[parent]), key=lambda e: e["kind"])
        if pe and pe.get("child") != bid:
            evidence.append({"kind": pe["kind"], "ref": pe["ref"], "family": True,
                             "note": f"through its parent {idx.by_id[parent]['name']} ({own[parent]}), not its own"})
        fam_status = strongest(own[f] for f in fam) if fam else None
        rows = sorted(rows_for.get(bid, []), key=lambda x: (RANK[x[0]], x[1]["sheet"] != "v2.0", x[1]["row"]))
        rec = {"id": bid, "status": own[bid],
               "evidence": [{k: v for k, v in e.items() if k not in ("status", "child")} for e in evidence],
               "adapter_row": {"sheet": rows[0][1]["sheet"], "row": rows[0][1]["row"]} if rows else None,
               "family": fam}
        if len(rows) > 1:      # the same benchmark on both sheets
            rec["adapter_rows"] = [{"sheet": r[1]["sheet"], "row": r[1]["row"]} for r in rows]
        # Who put it into Harbor format is a separate fact from where it stands: ATLAS-Finance is on
        # the Hub (status) and was packaged by its own authors (packaged_by).
        kinds = {e.get("status") for e in ev[bid]}
        rec["packaged_by"] = ("authors" if "authors_harbor" in kinds else
                              "team" if any(k and k.startswith("adapter_") for k in kinds) else
                              "third_party" if "third_party_harbor" in kinds else None)
        if fam_status and fam_status != "none":
            rec["family_status"] = fam_status
        out.append(rec)

    stats["adapter_rows"] = len(adapter.get("rows", []))
    stats["adapter_linked"] = stats["adapter_rows"] - len(unlinked)
    if verbose:
        for line in name_only:
            say(f"link: {line}")
        for u in unlinked:
            say(f"link: Adapter List row not linked: {u}")
    return out, {"stats": stats, "unlinked": unlinked, "name_only": name_only}


# ------------------------------------------------------------------ main

def load_scans(benchmarks: list[dict]) -> dict[tuple, dict]:
    out = {}
    for b in benchmarks:
        for kind, ident, _ in scan_targets(b):
            p = scan_path(kind, ident)
            if p.exists():
                out[(kind, ident)] = common.read_json(p)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m bp.link", description=__doc__.split("\n")[0])
    ap.add_argument("--scan-limit", type=int, default=150, help="most repository/dataset scans this run (default 150)")
    ap.add_argument("--scan", action="append", default=[], help="benchmark id or name to scan now, even if not due")
    ap.add_argument("--state", default=str(common.STATE), help="state directory to read and write")
    ap.add_argument("--quiet", action="store_true", help="do not list name-only matches and unlinked rows")
    args = ap.parse_args(argv)
    common.load_env()
    state = Path(args.state)

    benchmarks, source = load_benchmarks(state)
    adapter = common.read_json(state / "adapter.json", {}) or {}
    harbor = common.read_json(state / "harbor.json", {}) or {}
    profiles = common.read_jsonl(state / "profiles.jsonl")
    common.apply_relationships(benchmarks, common.by_id(profiles))
    say(f"link: {len(benchmarks)} benchmarks ({source}), {len(adapter.get('rows', []))} Adapter List rows, "
        f"{len(harbor.get('registry', []))} registry and {len(harbor.get('hub', []))} Hub datasets, {len(profiles)} profiles")
    if not benchmarks:
        print(f"RESULT {json.dumps({'attempted': 0, 'ok': 0, 'failed': 1, 'error': 'no benchmarks'})}")
        return 1

    # First pass without new scans, to know which benchmarks have no status yet.
    scans = load_scans(benchmarks)
    first, _ = build(benchmarks, adapter, harbor, profiles, scans, verbose=False)
    status = {r["id"]: r["status"] for r in first}
    forced = {s.lower() for s in args.scan}
    already = set()
    for row in adapter.get("rows", []):
        if row.get("status", "").startswith("Already harbor format"):
            already.add(norm(row["name"]))
    queue = []
    for b in benchmarks:
        is_forced = b["id"].lower() in forced or b.get("name", "").lower() in forced or norm(b.get("name", "")) in {norm(f) for f in forced}
        for kind, ident, _ in scan_targets(b):
            if not is_forced and not scan_due(scans.get((kind, ident))):
                continue
            prio = (0 if is_forced else 1 if name_keys(b) & already else 2 if status[b["id"]] in ("none", "listed") else 3,
                    b.get("parent") is not None, b["id"])
            queue.append((prio, kind, ident))
    queue = sorted(set(queue))
    seen, done, errors = set(), 0, 0
    for prio, kind, ident in queue:
        if (kind, ident) in seen:
            continue
        if done >= args.scan_limit and prio[0] != 0:
            break
        seen.add((kind, ident))
        res = run_scan(kind, ident)
        scans[(kind, ident)] = res
        done += 1
        error = res.get("error") or res.get("last_attempt", {}).get("note")
        errors += bool(error)
        hit = scan_hit(res)
        if hit or prio[0] == 0:
            say(f"link: scan {kind} {ident}: {error or hit or 'no Harbor task files or statement'}")
        if error and ("rate limit" in error.lower() or error.startswith("429")):
            warn("link: GitHub rate limit; stopping scans for this run")
            break
        time.sleep(0.2)
    due_left = len({(k, i) for _, k, i in queue}) - len(seen)

    previous = common.by_id(common.read_jsonl(state / "harbor_status.jsonl"))
    rows, info = build(benchmarks, adapter, harbor, profiles, scans, verbose=not args.quiet, previous=previous)
    common.write_jsonl(state / "harbor_status.jsonl", rows)
    st = info["stats"]
    by_status = Counter(r["status"] for r in rows)
    for s in PRECEDENCE:
        say(f"link: {s}: {by_status.get(s, 0)}")
    res = {"attempted": len(benchmarks), "ok": len(rows), "failed": 0, "source": source,
           "by_status": {s: by_status.get(s, 0) for s in PRECEDENCE},
           "adapter_rows": st["adapter_rows"], "adapter_linked": st["adapter_linked"],
           "adapter_unlinked": len(info["unlinked"]),
           "adapter_linked_share": round(st["adapter_linked"] / st["adapter_rows"], 4) if st["adapter_rows"] else None,
           "adapter_linked_by": {k[len("adapter_by_"):]: v for k, v in st.items() if k.startswith("adapter_by_")},
           "registry_matched": st["registry_matched"], "registry_unmatched": st["registry_unmatched"],
           "hub_matched": st["hub_matched"], "hub_unmatched": st["hub_unmatched"],
           "scans": done, "scan_errors": errors, "scan_hits": st["scan_hits"], "scan_reused": st["scan_reused"],
           "scans_due_left": due_left,
           "unlinked_rows": info["unlinked"]}
    print(f"RESULT {json.dumps(res, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
