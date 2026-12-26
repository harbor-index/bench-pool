"""Stage links: find the paper, repository and dataset of benchmarks that have none.

A benchmark that came from a leaderboard, the Adapter List, Harbor Hub or a DataCite/Crossref
record often has no arXiv id, repository or Hugging Face dataset, so the judge has nothing to
read. This stage looks them up, cheapest and most reliable source first:

  1. radar catalog: Benchmark Radar's files. An LLM Stats slug the benchmark links to is joined
     to a reviewed `identity.yml` group, else to the `llm_stats_ids` of
     `claire_library_signals.json`. By exact (variant-aware) name: Radar's curated library
     records (`lib_*`), the OpenCompass catalogue and the Claire catalogue CSV (only rows that
     introduce the benchmark, under a paper title that starts with its name).
  2. adapter list: the notes links of the benchmark's Adapter List row(s).
  3. harbor hub: the links of the benchmark's Hub dataset(s).
  4. project page: a page the benchmark links to, read for arXiv, GitHub and Hugging Face links
     that plausibly belong to it.
  5. arxiv title search: `ti:"<name>"`, accepted only when the title introduces a thing of that
     name, the name is distinctive and there is one such paper. At most --search-limit a run.

For a benchmark that has an arXiv paper but no repository or no dataset (at most --paper-limit a
run, in --order, most important first):

  6. hf papers: the Hugging Face paper page (`githubRepo`, authors' HF accounts) and the datasets
     whose card cites the paper.
  7. arxiv paper links: the abstract and comments, then the hrefs of the paper's arXiv HTML (else
     the URLs in its text). See `paper_finds` for what counts as the benchmark's own.

An arXiv id found by name (library, OpenCompass, Adapter List notes, project page) is kept only
when the paper's title or abstract carries the benchmark's name. A benchmark keeps one paper,
one repository and one dataset, from the most reliable source that had one.

Writes data/state/found_links.jsonl, one line per benchmark looked up, also when nothing was
found, so it is not looked up again for 14 days:

  {"id": "bp-003121", "checked": "2026-12-05",
   "links": [{"url": "https://arxiv.org/abs/2310.06770", "kind": "paper", "from": "radar catalog",
              "match": "exact name", "title": "SWE-bench: Can Language Models ..."}],
   "tried": ["radar catalog", "adapter list", "harbor hub", "project page", "arxiv title search"]}

`python3 -m bp.resolve` adds these links after a benchmark's own. Children are not looked up;
they show inside their parent.

    python3 -m bp.links                       # what is due; at most 150 arXiv searches
    python3 -m bp.links --search-limit 0      # sources 1-4 only
    python3 -m bp.links --limit 20 --only "SWE-bench"
    python3 -m bp.links --paper-only --paper-limit 600 --order data/work/judge/order_ids.txt
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import difflib
import gzip
import html
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common, priority, resolve
from bp.common import FetchError, say, warn

RECHECK_DAYS = 14
SEARCH_LIMIT = 150
ARXIV_PAUSE = 3.0
ARXIV_API = "https://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
SEARCH_MAX = 100

RADAR, ADAPTER, HUB, PAGE, SEARCH = "radar catalog", "adapter list", "harbor hub", "project page", "arxiv title search"
HF_PAPER, PAPER_LINKS = "hf papers", "arxiv paper links"
PAPER_SOURCES = (HF_PAPER, PAPER_LINKS)
SOURCES = (RADAR, ADAPTER, HUB, PAGE, SEARCH, HF_PAPER, PAPER_LINKS)
PAPER_LIMIT = 150            # benchmarks read from their paper in one run
PAPER_RECHECK_DAYS = 30
PAPER_CACHE = common.RAW / "paper_links"

ARXIV_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf|html)/|huggingface\.co/papers/|10\.48550/arxiv\.)(\d{4}\.\d{4,5})", re.I)
GITHUB_RE = re.compile(r"github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+?)(?:\.git)?(?=[/#?\"'<>\s)]|$)", re.I)
HF_DATA_RE = re.compile(r"huggingface\.co/datasets/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?)(?=[/#?\"'<>\s)]|$)", re.I)
NOT_OWNERS = {"orgs", "topics", "search", "features", "sponsors", "settings", "marketplace", "about", "login",
              "apps", "collections", "enterprise", "pricing", "site", "trending", "explore", "notifications"}
# Repositories that hold many benchmarks, or a framework, and are not any one benchmark's own.
SHARED_REPOS = {"evaleval/benchmark-saturation", "harbor-framework/harbor", "laude-institute/harbor",
                "openai/simple-evals", "openai/evals", "ukgovernmentbeis/inspect_evals",
                "google-research/google-research", "huggingface/transformers", "huggingface/datasets",
                "huggingface/lighteval", "eleutherai/lm-evaluation-harness", "open-compass/opencompass",
                "open-compass/vlmevalkit", "stanford-crfm/helm", "facebookresearch/fairseq",
                "microsoft/unilm", "allenai/olmes", "kaggle/kaggle-benchmarks", "zenodo/zenodo-rdm",
                "eliahuhorwitz/academic-project-page-template", "nerfies/nerfies.github.io",
                "openai/frontier-evals", "lm-sys/fastchat", "microsoft/rd-agent"}
# Hosts whose pages are not a benchmark's own project page.
NOT_PAGES = ("llm-stats.com", "artificialanalysis.ai", "epoch.ai", "paperswithcode.com", "evaleval",
             "hub.harborframework.com", "harborframework.com", "huggingface.co", "github.com", "arxiv.org",
             "kaggle.com", "doi.org", "x.com", "twitter.com", "youtube.com", "linkedin.com", "docs.google.com",
             "openreview.net", "biorxiv.org", "medrxiv.org", "semanticscholar.org", "openalex.org")
# Single words that are too common to look up by name alone.
COMMON = {"aider", "arena", "atlas", "bench", "benchmark", "chart", "code", "coder", "drop", "eval", "exam",
          "games", "graph", "hello", "humans", "index", "logic", "math", "maze", "medic", "omni", "party",
          "photo", "piqa", "plan", "pope", "puzzle", "quest", "race", "radar", "react", "ruler", "score",
          "search", "simple", "spider", "story", "tasks", "terminal", "tools", "trust", "video", "vision",
          "voice", "web", "world", "writing", "agent", "agents", "browse", "travel", "retail", "airline",
          "finance", "health", "legal", "science", "chemistry", "physics", "biology", "security", "safety"}
# A paper found by title search must be filed under one of these and read as an evaluation resource:
# "TRAIL: Topology Authentication in RPL" (cs.NI) is not the agent benchmark TRAIL.
AI_CATEGORIES = {"cs.CL", "cs.AI", "cs.LG", "cs.SE", "cs.CV", "cs.IR", "cs.MA", "cs.RO", "cs.HC", "cs.CR", "cs.CY",
                 "cs.SD", "cs.MM", "cs.NE", "cs.DB", "cs.PL", "stat.ML", "eess.AS", "eess.IV"}
EVAL_WORDS = re.compile(r"benchmark|dataset|evaluat|test suite|leaderboard|tasks", re.I)
VARIANT_WORDS = r"(?:\+|plus|pro|lite|mini|verified|live|hard|easy|full|max|ultra|multimodal|multilingual|v\d[\w.]*|\d[\w.]*)"


# ------------------------------------------------------------------ names

def key(text: str) -> str:
    """`common.norm`, with "+" kept as "plus" so MBPP+ is not MBPP."""
    return common.norm((text or "").replace("+", " plus "))


def names(bench: dict) -> list[str]:
    """The benchmark's name and aliases, as keys, name first."""
    out = []
    for n in [bench.get("name") or ""] + list(bench.get("aliases") or []):
        k = key(n)
        if len(k) >= 3 and k not in out:
            out.append(k)
    return out


def distinctive(name: str) -> bool:
    """Not a common word: at least 5 characters or a digit/hyphen, and not a plain dictionary word."""
    k = key(name)
    if len(k) < 5 and not re.search(r"\d|-", name):
        return False
    if len(k) < 3:
        return False
    word = name.strip()
    if re.fullmatch(r"[A-Za-z]+", word):
        if k in COMMON:
            return False
        # "Aider", "spider": one plain word, no capital inside, short: likely an English word.
        plain = word[1:] == word[1:].lower() and not word.isupper()
        if plain and len(k) <= 6:
            return False
    return True


def similar(name_key: str, other: str) -> bool:
    """A repository or dataset name that reads as the benchmark's name. A shorter name with a variant
    word left over ("SWE-bench" for SWE-bench Multimodal) is the base benchmark's, not this one's."""
    other = key(other)
    if len(name_key) < 3 or len(other) < 3:
        return False
    if name_key in other:
        return True
    if other in name_key and len(other) >= 5:
        rest = name_key.replace(other, "", 1)
        return rest in ("bench", "benchmark", "dataset", "eval", "evals", "suite") or bool(re.fullmatch(r"v?\d+", rest))
    return difflib.SequenceMatcher(None, name_key, other).ratio() >= 0.75


def variant_in_title(name: str, title: str) -> bool:
    """The title names a version or variant of the name: "RewardBench 2", "VitaBench 2.0", "SWE-bench+"."""
    pat = _name_pattern(name)
    if not pat:
        return False
    title = " ".join(title.replace("’", "'").split())
    return bool(re.search(rf"(?<![A-Za-z0-9]){pat}[\s\-_]*{VARIANT_WORDS}(?![A-Za-z])", title, re.I))


# ------------------------------------------------------------------ urls

def own_repo(owner: str, repo: str) -> str | None:
    repo = repo.rstrip(".")
    if owner.lower() in NOT_OWNERS or not owner.strip(".") or repo.lower() in ("", "issues", "pulls") \
            or repo.lower().endswith(".github.io"):
        return None
    full = f"{owner}/{repo}"
    return None if full.lower() in SHARED_REPOS else full


def classify(url: str) -> tuple[str, str, str] | None:
    """(kind, canonical url, identifier) for an arXiv paper, GitHub repository or HF dataset."""
    m = ARXIV_RE.search(url)
    if m:
        return "paper", f"https://arxiv.org/abs/{m.group(1)}", m.group(1)
    m = HF_DATA_RE.search(url)
    if m and m.group(1).split("/")[0].strip(".") and m.group(1).rstrip("."):
        ds = m.group(1).rstrip(".")
        return "data", f"https://huggingface.co/datasets/{ds}", ds
    m = GITHUB_RE.search(url)
    if m and "github.com" in url.lower() and not re.search(r"\.github\.io", url, re.I):
        repo = own_repo(m.group(1), m.group(2))
        if repo:
            return "code", f"https://github.com/{repo}", repo
    return None


def artifact_url(art: str) -> str | None:
    """Radar's `arxiv:2608.08814`, `gh:owner/repo`, `hf:owner/name` as a URL."""
    kind, _, ident = art.partition(":")
    if kind == "arxiv" and re.fullmatch(r"\d{4}\.\d{4,5}", ident):
        return f"https://arxiv.org/abs/{ident}"
    if kind == "gh" and "/" in ident and ident.lower() not in SHARED_REPOS:
        return f"https://github.com/{ident}"
    if kind == "hf" and "/" in ident:
        return f"https://huggingface.co/datasets/{ident}"
    return None


def llm_stats_slugs(bench: dict) -> list[str]:
    out = []
    for link in bench.get("links") or []:
        m = re.search(r"llm-stats\.com/benchmarks/([^/?#]+)", link["url"])
        if m:
            slug = urllib.parse.unquote(m.group(1)).lower()
            if slug not in out:
                out.append(slug)
    return out


def has_something(links: list[dict]) -> bool:
    """An arXiv paper, a repository that is the benchmark's own, or a Hugging Face dataset."""
    for link in links:
        if link.get("kind") == "leaderboard":
            continue
        if classify(link["url"]):
            return True
    return False


# ------------------------------------------------------------------ titles

def _name_pattern(name: str) -> str:
    name = re.sub(r"\s*\([^)]*\)\s*", " ", name).replace("’", "'")
    parts = re.findall(r"[A-Za-z0-9]+|\+", name)
    pat = []
    for p in parts:
        pat.append(r"(?:\+|plus)" if p == "+" else re.escape(p))
    return r"[\s\-_.'’]*".join(pat)


def title_starts(name: str, title: str) -> bool:
    """The title opens with the name, then a separator: "<Name>: ...", "The <Name> Benchmark: ...", or
    is the name alone. "SWE-bench Pro: ..." and "SWE-bench+: ..." do not open with "SWE-bench"."""
    pat = _name_pattern(name)
    if not pat:
        return False
    title = " ".join(title.replace("’", "'").split())
    return bool(re.match(rf"^(?:the\s+)?{pat}(?:\s+(?:benchmark|dataset|suite|challenge|corpus|leaderboard|arena))?"
                         rf"\s*(?::|\s[-–—]\s|[–—]|\?|!|$|,\s+(?:a|an|the)\s)", title, re.I))


def title_introduces(name: str, title: str) -> bool:
    """The title names the thing it introduces with this name (see title_starts), or says
    ": the <Name> benchmark", "Introducing <Name>", "<Name>, a ..."."""
    if title_starts(name, title):
        return True
    pat = _name_pattern(name)
    if not pat:
        return False
    title = " ".join(title.replace("’", "'").split())
    after = r"(?![A-Za-z0-9+\-])"
    forms = [
        rf":\s+the\s+{pat}\s+(?:benchmark|dataset|suite){after}",
        rf"(?:^|:\s+)(?:introducing|presenting)\s+{pat}{after}(?!\s*{VARIANT_WORDS}\b)",
        rf"(?:^|:\s+){pat},\s+(?:a|an)\s",
    ]
    return any(re.search(f, title, re.I) for f in forms)


def choose_paper(name: str, papers: list[dict], published: str | None = None) -> tuple[dict | None, str]:
    """The one paper that introduces `name`, from papers sorted oldest first; (None, why) otherwise."""
    accepted = [p for p in papers if title_introduces(name, p["title"])]
    if published:
        try:
            limit = (dt.date.fromisoformat(published[:10]) + dt.timedelta(days=120)).isoformat()
            accepted = [p for p in accepted if not p.get("published") or p["published"] <= limit]
        except ValueError:
            pass
    if not accepted:
        return None, "no title introduces this name"
    ids = {p["id"] for p in accepted}
    if len(ids) == 1:
        return accepted[0], "one paper introduces this name"
    starts = [p for p in accepted if title_starts(name, p["title"])]
    first = min(accepted, key=lambda p: (p.get("published") or "9999", p["id"]))
    if len(starts) == 1 and starts[0]["id"] == first["id"]:
        return first, "the earliest paper, and the only one whose title opens with the name"
    return None, f"{len(ids)} papers could be it"


# ------------------------------------------------------------------ arXiv

class Arxiv:
    def __init__(self, pause: float = ARXIV_PAUSE):
        self.pause = pause
        self.last = 0.0
        self.calls = 0
        self.failed = 0

    def _get(self, params: dict) -> ET.Element:
        wait = self.pause - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        try:
            self.calls += 1
            body = common.fetch(ARXIV_API + "?" + urllib.parse.urlencode(params), timeout=60, tries=3)
        finally:
            self.last = time.time()
        return ET.fromstring(body)

    @staticmethod
    def entries(root: ET.Element) -> list[dict]:
        out = []
        for e in root.findall(f"{ATOM}entry"):
            ident = re.sub(r"v\d+$", "", (e.findtext(f"{ATOM}id") or "").rsplit("/abs/", 1)[-1])
            if not re.fullmatch(r"\d{4}\.\d{4,5}", ident):
                continue
            out.append({"id": ident, "title": " ".join((e.findtext(f"{ATOM}title") or "").split()),
                        "abstract": " ".join((e.findtext(f"{ATOM}summary") or "").split()),
                        "published": (e.findtext(f"{ATOM}published") or "")[:10],
                        "category": (e.find("{http://arxiv.org/schemas/atom}primary_category").get("term")
                                     if e.find("{http://arxiv.org/schemas/atom}primary_category") is not None else "")})
        return out

    def search_title(self, name: str) -> tuple[list[dict], int]:
        root = self._get({"search_query": f'ti:"{name}"', "sortBy": "submittedDate", "sortOrder": "ascending",
                          "max_results": SEARCH_MAX})
        total = int(root.findtext("{http://a9.com/-/spec/opensearch/1.1/}totalResults") or 0)
        return self.entries(root), total

    def papers(self, ids: list[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        ids = sorted(set(ids))
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            try:
                for p in self.entries(self._get({"id_list": ",".join(chunk), "max_results": len(chunk)})):
                    out[p["id"]] = p
            except (FetchError, ET.ParseError) as err:
                self.failed += 1
                warn(f"  arxiv: could not read {len(chunk)} papers: {err}")
        return out


def paper_query(bench, titles):
    """A short name needs a unique paper title from this benchmark's own records."""
    name = bench["name"]
    if distinctive(search_name(name)):
        return name
    matches = {titles[rid] for rid in bench.get("rids", []) if rid in titles
               and title_introduces(name, titles[rid]) and distinctive(search_name(titles[rid]))}
    return next(iter(matches)) if len(matches) == 1 else None


def search_name(name: str) -> str:
    """The benchmark's name as arXiv can search it: no brackets, odd symbols or curly quotes."""
    name = re.sub(r"\([^)]*\)", " ", name).replace("’", "'")
    return " ".join(re.sub(r"[^\w .+'-]+", " ", name).split())


# ------------------------------------------------------------------ source 1: Radar

def _latest(pattern: str) -> Path | None:
    from bp.collect import radar
    files = sorted(list(radar.BOARDS.glob(pattern)) + list(radar.OLD_BOARDS.glob(pattern)), key=lambda p: p.name)
    return files[-1] if files else None


def _read_csv(path: Path | None) -> list[dict]:
    if not path:
        return []
    csv.field_size_limit(10**9)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


class Radar:
    """Benchmark Radar's catalogue, indexed for lookups. Content CC BY-NC-SA 4.0."""

    def __init__(self, signals: dict | None = None, identity: dict | None = None, claire: list[dict] | None = None,
                 opencompass: list[dict] | None = None):
        self.ok = any(x for x in (signals, identity, claire, opencompass))
        self.by_slug_identity: dict[str, list[str]] = {}
        for g in (identity or {}).get("equivalent") or []:
            anchors = [a for a in g.get("anchors") or [] if isinstance(a, str)]
            for m in g.get("members") or []:
                if isinstance(m, str) and m.startswith("llm-stats:"):
                    self.by_slug_identity[m.split(":", 1)[1].lower()] = anchors
        self.records = (signals or {}).get("records") or {}
        self.by_slug: dict[str, list[str]] = defaultdict(list)
        self.lib: dict[str, list[str]] = defaultdict(list)
        for rid, rec in self.records.items():
            for s in rec.get("llm_stats_ids") or []:
                self.by_slug[s.lower()].append(rid)
            if rid.startswith("lib_"):
                self.lib[key(rid[4:])].append(rid)
        self.claire: dict[str, list[dict]] = defaultdict(list)
        for row in claire or []:
            try:
                extra = json.loads(row.get("extra_json") or "{}")
            except ValueError:
                extra = {}
            try:
                aliases = json.loads(row.get("aliases") or "[]")
            except ValueError:
                aliases = []
            row = dict(row, _title=extra.get("paperTitle") or "")
            for n in {key(x) for x in [row.get("name") or ""] + [a for a in aliases if isinstance(a, str)]}:
                if len(n) >= 3:
                    self.claire[n].append(row)
        self.oc: dict[str, list[dict]] = defaultdict(list)
        for row in opencompass or []:
            for n in {key(row.get("name") or ""), key(row.get("detail_title") or "")}:
                if len(n) >= 3:
                    self.oc[n].append(row)

    @classmethod
    def load(cls) -> "Radar":
        from bp.collect import radar
        signals = identity = None
        text, how = radar.load_yml("catalog/claire_library_signals.json")
        if text:
            try:
                signals = json.loads(text)
            except ValueError as err:
                warn(f"  radar: claire_library_signals.json not read: {err}")
        text, how = radar.load_yml("catalog/identity.yml")
        if text:
            try:
                identity = radar.parse_yaml(text)
            except ValueError as err:
                warn(f"  radar: identity.yml not read: {err}")
        claire = _read_csv(_latest("claire_radar_benchmarks_*.csv"))
        oc = _read_csv(_latest("opencompass_hub_catalog_*.csv"))
        say(f"radar: {len((signals or {}).get('records') or {})} signal records, "
            f"{len((identity or {}).get('equivalent') or [])} identity groups, {len(claire)} catalogue rows, "
            f"{len(oc)} OpenCompass rows")
        return cls(signals, identity, claire, oc)

    def _record_links(self, rid: str) -> list[str]:
        arts = self.records[rid].get("artifacts") or []
        if sum(a.startswith("arxiv:") for a in arts) > 1:
            return []          # a second, unrelated work is mixed in (bm_livecodebench, lib_mmmu)
        return [u for u in (artifact_url(a) for a in arts) if u]

    def _slug_records(self, slug: str) -> list[str]:
        """Records listing this LLM Stats slug. A record listing several slugs speaks for a variant
        ("mbpp+") only when no other slug of it is a shorter form ("mbpp"); a record that lists only
        spellings of this slug wins over one that lists others."""
        sk = key(slug.replace("-", " "))
        recs = []
        for rid in self.by_slug.get(slug, []):
            mine = {key(s.replace("-", " ")) for s in self.records[rid].get("llm_stats_ids") or []}
            if any(o != sk and sk.startswith(o) for o in mine):
                continue
            recs.append((mine == {sk}, rid))
        dedicated = [rid for d, rid in recs if d]
        return dedicated if dedicated else [rid for _, rid in recs]

    def lookup(self, bench: dict, verify: list) -> list[dict]:
        """Candidate links, most reliable first. Name-based ones that need their paper checked are
        added to `verify`."""
        out: list[dict] = []
        ks = names(bench)
        # Only the listings under the benchmark's own name: a group may also hold its base's
        # listing ("humaneval" inside HumanEval+), whose paper is not this one.
        slugs = llm_stats_slugs(bench)
        mine = [s for s in slugs if key(s.replace("-", " ")) in ks]
        if not mine and len(slugs) == 1:
            mine = slugs
        for slug in mine:
            if slug in self.by_slug_identity:
                for a in self.by_slug_identity[slug]:
                    u = artifact_url(a)
                    if u:
                        out.append({"url": u, "match": f"LLM Stats id {slug} (reviewed identity group)"})
                continue
            recs = self._slug_records(slug)
            if len(recs) == 1:
                for u in self._record_links(recs[0]):
                    out.append({"url": u, "match": f"LLM Stats id {slug}"})
        if out:
            return out
        for k in ks:
            for rid in self.lib.get(k, [])[:1] if len(self.lib.get(k, [])) == 1 else []:
                for u in self._record_links(rid):
                    out.append({"url": u, "match": "exact name (Radar library)", "_verify": True, "_group": rid})
        rows = {id(r): r for k in ks for r in self.oc.get(k, [])}
        if len(rows) == 1:
            row = next(iter(rows.values()))
            if not distinctive(bench["name"]) and not classify(row.get("paper_url") or ""):
                row = {}            # "VIBE": a short name and no paper to check it against
            for u in (row.get("paper_url"), row.get("github_url"), row.get("detail_download_urls"),
                      row.get("official_website_url")):
                for part in re.split(r"[\s|,;]+", u or ""):
                    if part.startswith("http") and classify(part):
                        out.append({"url": part, "match": "exact name (OpenCompass catalogue)", "_verify": True,
                                    "_group": "oc:" + str(row.get("name"))})
        slugs = set(slugs)
        rows = {}
        for k in ks:
            for r in self.claire.get(k, []):
                if r.get("relation") != "introduces":
                    continue
                spelled = r.get("name") or ""
                if not (title_starts(spelled, r["_title"]) or title_starts(bench["name"], r["_title"])):
                    continue
                if slugs:
                    listed = {s.lower() for s in (self.records.get(r.get("origin_record_id") or "") or {}).get("llm_stats_ids") or []}
                    if not slugs & listed:
                        continue
                rows[id(r)] = r
        papers = {r.get("paper_url") for r in rows.values()}
        if len(rows) >= 1 and len(papers) == 1:
            for r in rows.values():
                for u in (r.get("paper_url"), r.get("repo_url"), r.get("dataset_url")):
                    if u and classify(u):
                        out.append({"url": u, "match": "exact name (Radar catalogue, introduces)", "_verify": True,
                                    "_group": "claire:" + str(r.get("benchmark_id"))})
        return out


# ------------------------------------------------------------------ sources 2 and 3

def adapter_lookup(bench: dict, rows: list[dict]) -> tuple[list[dict], list[str]]:
    """(candidate links, project pages to read) from the benchmark's Adapter List rows."""
    ks = set(names(bench))
    out, pages = [], []
    for row in rows:
        if key(row.get("name") or "") not in ks:
            continue
        urls = [row.get("link") or ""] + list(row.get("notes_links") or [])
        found = [(u, classify(u)) for u in urls if u]
        arx = {c[2] for _, c in found if c and c[0] == "paper"}
        for u, c in found:
            if c is None:
                if u.startswith("http") and not any(h in u.lower() for h in NOT_PAGES):
                    pages.append(u)
                continue
            if c[0] == "paper" and len(arx) > 1:
                continue
            out.append({"url": c[1], "match": f"Adapter List row {row.get('sheet')} {row.get('row')}", "_verify": True})
    return out, pages


def hub_lookup(bench: dict, slugs: list[str], hub: dict[str, dict]) -> list[dict]:
    out = []
    for slug in slugs:
        for u in (hub.get(slug) or {}).get("links") or []:
            if classify(u):
                out.append({"url": u, "match": f"Hub dataset {slug}"})
    return out


# ------------------------------------------------------------------ source 4

def read_page(url: str) -> str:
    body = common.fetch(url, headers={"User-Agent": "Mozilla/5.0 (compatible; bench-pool links)"}, timeout=20, tries=1)
    return html.unescape(body[:800_000].decode("utf-8", "replace"))


def page_links(bench: dict, text: str) -> list[dict]:
    """Links on a project page that plausibly belong to the benchmark: the one arXiv paper the page
    cites (several: none), and a repository or dataset whose name reads as the benchmark's. A page's
    only repository is not enough: it is often a template's, a framework's or the host's footer link."""
    ks = names(bench)[:3]
    out = []
    papers = Counter(ARXIV_RE.findall(text))
    if len(papers) == 1:
        out.append({"url": f"https://arxiv.org/abs/{next(iter(papers))}", "match": "the one paper the page cites", "_verify": True})
    repos = Counter(r for r in (own_repo(m.group(1), m.group(2)) for m in GITHUB_RE.finditer(text)) if r)
    sets = Counter(c[2] for c in (classify("https://huggingface.co/datasets/" + d) for d in HF_DATA_RE.findall(text)) if c)
    for found, base in ((repos, "https://github.com/"), (sets, "https://huggingface.co/datasets/")):
        like = [r for r in found if any(similar(k, r.split("/")[1]) for k in ks)]
        if like:
            best = max(like, key=lambda r: (found[r], difflib.SequenceMatcher(None, ks[0], key(r.split("/")[1])).ratio()))
            out.append({"url": base + best, "match": "the page links it and its name reads as the benchmark's"})
    return out


def candidate_pages(bench: dict, extra: list[str]) -> list[str]:
    pages = []
    for u in [l["url"] for l in bench.get("links") or [] if l.get("kind") in ("web", "paper", "data")] + extra:
        low = u.lower()
        if not low.startswith("http") or any(h in low for h in NOT_PAGES) or classify(u):
            continue
        if re.search(r"\.(pdf|csv|json|zip|tar|gz)(?:$|\?)", low):
            continue
        if u not in pages:
            pages.append(u)
    return pages[:2]


# ------------------------------------------------------------------ combining

def paper_ok(bench: dict, paper: dict | None) -> bool:
    """A paper found by name is this benchmark's when its title or abstract carries the benchmark's
    name, and its title does not name a version or variant of it ("RewardBench 2" for RewardBench)."""
    if not paper:
        return False
    ks = names(bench)
    text = key(paper.get("title", "") + " " + paper.get("abstract", ""))
    if not any(k in text for k in ks[:1] + [k for k in ks[1:] if len(k) >= 5]):
        return False
    spellings = [bench.get("name") or ""] + list(bench.get("aliases") or [])
    return not any(variant_in_title(n, paper.get("title", "")) for n in spellings if len(key(n)) >= 3)


def finish(cands: list[dict], src: str, bench: dict, papers: dict[str, dict]) -> list[dict]:
    """Canonical links from one source. A paper found by name must pass `paper_ok`; when it does
    not, the other links that came with it (the same catalogue row) are dropped too."""
    out, bad_groups = [], set()
    for c in cands:
        cl = classify(c["url"])
        if cl and cl[0] == "paper" and c.get("_verify") and not paper_ok(bench, papers.get(cl[2])):
            bad_groups.add(c.get("_group") or id(c))
    for c in cands:
        cl = classify(c["url"])
        if not cl or (c.get("_group") or id(c)) in bad_groups:
            continue
        kind, url, ident = cl
        link = {"url": url, "kind": kind, "from": src, "match": c["match"]}
        if kind == "paper" and papers.get(ident):
            link["title"] = papers[ident]["title"][:200]
        out.append(link)
    return out


def merge(found: list[dict], new: list[dict], own: list[dict]) -> list[dict]:
    """Add `new` to `found`: one paper, one repository, one dataset, never one the benchmark already has."""
    have_kinds = {l["kind"] for l in found}
    own_urls = {l["url"].rstrip("/").lower() for l in own}
    own_kinds = {c[0] for c in (classify(l["url"]) for l in own if l.get("kind") != "leaderboard") if c}
    for link in new:
        if link["kind"] in have_kinds or link["kind"] in own_kinds or link["url"].rstrip("/").lower() in own_urls:
            continue
        found.append(link)
        have_kinds.add(link["kind"])
    return found


def found_ok(row: dict) -> bool:
    return bool(row.get("links"))


def last_checked(row: dict) -> str:
    return max(row.get("checked") or "", ((row.get("last_attempt") or {}).get("at") or "")[:10])


def combine(prev: dict | None, new: dict, cutoff: str) -> dict:
    """This run's row for a benchmark, given the earlier one. An empty re-check keeps the earlier
    links (`common.keep_good`); a re-check that finds something keeps earlier links of kinds it did
    not find. Sources tried within the hold period stay tried."""
    if not prev:
        return new
    fresh = last_checked(prev) >= cutoff
    tried = [s for s in SOURCES if s in (new.get("tried") or []) or (fresh and s in (prev.get("tried") or []))]
    # The paper sources keep their own clock (`paper_checked`), so they stay tried whatever `checked` says.
    tried = [s for s in SOURCES if s in tried or (s in PAPER_SOURCES and s in (prev.get("tried") or []))]
    row = common.keep_good(prev, new, found_ok)
    if row is new:
        row = dict(new, tried=tried)
        kinds = {l["kind"] for l in new["links"]}
        row["links"] = new["links"] + [l for l in prev.get("links") or [] if l["kind"] not in kinds]
    else:
        row["tried"] = [s for s in SOURCES if s in (prev.get("tried") or []) or s in (new.get("tried") or [])]
    for f in ("paper_checked", "paper_arxiv"):
        if f in prev and f not in row:
            row[f] = prev[f]
    return row


# ------------------------------------------------------------------ ordering for the search

def attention(benches: list[dict], state: Path) -> dict[str, tuple]:
    """Sort keys: on the Adapter List first, then most models on cards and leaderboards, then newest."""
    status = common.read_jsonl(state / "harbor_status.jsonl")
    on_list = {s["id"] for s in status if s.get("adapter_row") or s.get("adapter_rows")}
    boards = (common.read_json(state / "leaderboards.json") or {}).get("benchmarks") or []
    by_url = defaultdict(int)
    by_name = defaultdict(int)
    for e in boards:
        n = int(e.get("models") or 0)
        if e.get("url"):
            by_url[e["url"]] = max(by_url[e["url"]], n)
        by_name[key(e.get("name") or "")] = max(by_name[key(e.get("name") or "")], n)
    cards = (common.read_json(state / "model_cards.json") or {}).get("benchmarks") or []
    by_card = defaultdict(int)
    for c in cards:
        by_card[key(c.get("name") or "")] += len(c.get("cards") or [])
    out = {}
    for b in benches:
        models = max([by_url.get(l["url"], 0) for l in b.get("links") or []] + [by_name.get(k, 0) for k in names(b)] + [0])
        models += sum(by_card.get(k, 0) for k in names(b)[:1])
        newest = b.get("published") or b.get("first_seen") or ""
        out[b["id"]] = (0 if b["id"] in on_list else 1, -models, "".join(chr(255 - ord(ch)) for ch in newest), b["id"])
    return out


# ------------------------------------------------------------------ sources 6 and 7: the benchmark's own paper
#
# For a benchmark with an arXiv paper but no repository or dataset: the Hugging Face paper page
# (its `githubRepo`, the datasets that cite the paper) and the links in the paper itself (abstract
# and comments from the arXiv API, the hrefs of the arXiv HTML, else the URLs in the PDF text).
# A paper links many repositories (baselines, tools, other benchmarks), so a link is taken only
# with evidence that it is this benchmark's own; see `paper_finds`.

# Repositories and dataset owners that appear in papers but are never a benchmark's own.
PAPER_NOISE = {"arxiv/html_feedback", "brucemiller/latexml"}
NOISE_OWNERS = {"arxiv", "brucemiller"}
GENERIC = ("bench", "benchmark", "dataset", "data", "eval", "evals", "evaluation", "suite", "official", "public",
           "release", "code", "repo", "hf", "test", "testset")
# A sentence that says the authors release something here: "Our code and data are available at".
OWN_RE = re.compile(
    r"\b(?:our|this|the proposed)\s+(?:[\w-]+\s+){0,3}?(?:code|codes|data|dataset|datasets|benchmark|benchmarks|"
    r"implementation|repository|resources|materials|suite|toolkit|environment|environments|leaderboard|tasks)\b"
    r"[^.!?]{0,120}?\b(?:available|release[sd]?|open[- ]?sourced?|publicly|hosted|can be found|accessible|download)"
    r"|\bwe\s+(?:[\w-]+\s+){0,3}?(?:release|open[- ]?source|publish|provide|make)\b[^.!?]{0,80}?"
    r"\b(?:code|data|dataset|benchmark|implementation|repository)", re.I)
URL_TEXT_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:github\.com|huggingface\.co/datasets)/[^\s)\]}>\"'<,;]+", re.I)
ANCHOR_RE = re.compile(r"<a\s[^>]*?href=\"([^\"]+)\"", re.I)
INTRO_RE = re.compile(r"\n\s*(?:1|I)?\s*\.?\s*Introduction\s*\n", re.I)


VARIANT_KEYS = re.compile(r"(?:plus|pro|lite|mini|verified|live|hard|easy|full|max|ultra|multimodal|multilingual|small|tiny|"
                          r"extended|extra|v?\d+\w*)")
TRAIN_RE = re.compile(r"(?<![a-z])(?:train|training|sft|dpo|grpo|rl|trajector(?:y|ies)|traces?)(?![a-z])", re.I)


def variant_of(ks: list[str], other: str) -> bool:
    """`other` names a version or variant of the benchmark: "Global-MMLU-Lite", "mmlu-redux-2.0", "Multi-SWE-bench"."""
    o = key(other)
    for k in ks:
        if o != k and o.startswith(k) and VARIANT_KEYS.fullmatch(o[len(k):]) and not re.fullmatch(r"v?10*", o[len(k):]):
            return True
        if o != k and o.endswith(k) and o[:-len(k)] in ("multi", "mini", "live"):
            return True
    return False


def name_match(name_key: str, other: str) -> bool:
    """Stricter than `similar`: the other name is this name, or this name with a generic word added
    ("medxpertqa-bench"), never a variant ("SWE-bench_Lite", "Multi-SWE-bench", "ARC-AGI-2")."""
    o = key(other)
    if len(name_key) < 3 or not o:
        return False
    if o == name_key:
        return True
    if len(name_key) < 5:          # "piqa", "mlvu": the exact name only
        return False
    for g in GENERIC:
        if o in (name_key + g, g + name_key):
            return True
        if len(o) >= 5 and name_key == o + g:
            return True
    return False


def _strip(fragment: str) -> str:
    text = re.sub(r"(?is)<(script|style|math)[^>]*>.*?</\1>", " ", fragment)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return " ".join(text.split())


def html_anchors(page: str) -> list[dict]:
    """GitHub and Hugging Face dataset links of an arXiv (LaTeXML) HTML paper, each with where it is
    (`front`: title, authors, abstract and title footnotes; `body`; `bib`: the reference list) and the
    text just before it."""
    end = page.find("</article>")
    page = page[:end] if end > 0 else page
    first = page.find('class="ltx_section')
    if first < 0:
        ab = page.find('class="ltx_abstract')
        first = ab + 5000 if ab >= 0 else 0
    bib = page.find('class="ltx_bibliography')
    after_bib = page.find('class="ltx_appendix', bib) if bib >= 0 else -1
    out = []
    for m in ANCHOR_RE.finditer(page):
        url = html.unescape(m.group(1))
        if not classify(url) or classify(url)[0] == "paper":
            continue
        pos = m.start()
        if bib >= 0 and pos >= bib and (after_bib < 0 or pos < after_bib):
            where = "bib"
        else:
            where = "front" if pos < first else "body"
        before = _strip(page[max(0, pos - 4000):pos])[-300:]
        out.append({"url": url, "where": where, "context": before})
    return out


def text_anchors(text: str) -> list[dict]:
    """The same, from a paper's plain text (PDF or cached HTML text, reference list already cut):
    URLs written out, `front` before the Introduction heading."""
    intro = INTRO_RE.search(text[:30000])
    first = intro.start() if intro else min(len(text), 2500)
    cut = text.find("[reference list removed]")
    out = []
    for m in URL_TEXT_RE.finditer(text):
        url = m.group(0).rstrip(".")
        if not url.lower().startswith("http"):
            url = "https://" + url
        if not classify(url):
            continue
        where = "bib" if 0 <= cut < m.start() and "Appendix" not in text[cut:m.start()] else \
            ("front" if m.start() < first else "body")
        out.append({"url": url, "where": where, "context": " ".join(text[max(0, m.start() - 300):m.start()].split())})
    return out


def abstract_anchors(entry: dict | None) -> list[dict]:
    out = []
    for field in ("summary", "comment"):
        for m in URL_TEXT_RE.finditer((entry or {}).get(field) or ""):
            url = m.group(0).rstrip(".")
            url = url if url.lower().startswith("http") else "https://" + url
            if classify(url):
                out.append({"url": url, "where": "abstract" if field == "summary" else "comment", "context": ""})
    return out


def _paper_ident(url: str) -> tuple[str, str] | None:
    """(kind, owner/name) of a code or data link that may be a benchmark's own; None for noise."""
    c = classify(url)
    if not c or c[0] == "paper" or any(a in url.lower() for a in _aggregators()):
        return None
    ident = c[2]
    if ident.lower() in PAPER_NOISE or ident.split("/")[0].lower() in NOISE_OWNERS:
        return None
    return c[0], ident


def _aggregators() -> tuple[str, ...]:
    from bp.judge import packets
    return packets.AGGREGATORS


def paper_finds(bench: dict, need: set[str], hf: dict | None, hf_sets: list[dict], abstract: dict | None,
                anchors: list[dict], trusted: bool, taken: dict[str, str], check=None) -> list[dict]:
    """The repository and dataset that are this benchmark's own, from what its paper says.

    `hf`: the Hugging Face paper page (or None); `hf_sets`: datasets that cite the paper; `abstract`:
    {"summary", "comment"} from arXiv; `anchors`: links in the paper (see html_anchors); `trusted`: the
    paper carries the benchmark's name and no other benchmark has this paper; `taken`: {repo or
    dataset, lower case: id of the benchmark that has it}, so another benchmark's link is not taken.
    `check(kind, ident, strict)` looks the candidate up (GitHub, Hugging Face) and returns its canonical
    name, or None: it does not exist, it is a fork, or (strict) it does not mention the benchmark.

    Evidence, strongest first; the first candidate that passes its check is taken:
      1. a repository or dataset named like the benchmark that the paper or its HF page links (its own
         name, else its owner's when the paper links one repository of that owner);
      2. (trusted paper) the HF page's repository;
      3. (trusted paper) the one link in the abstract or comments, else the one on the first page,
         else the one in a sentence saying the authors release it; several: none;
      4. data only: a dataset that cites the paper on HF (see _cited_dataset).
    Candidates from 2 and 3 must mention the benchmark (strict check). The HF page's repository
    guessed by HF ("auto"; "ygan/spider", a fork, for Spider) needs the paper to link it too, unless
    it is named like the benchmark. A variant of the name ("Global-MMLU-Lite") is never taken, nor a
    training set or traces unless named exactly like the benchmark.
    """
    ks = names(bench)
    bid = bench["id"]
    hf = hf or {}
    check = check or (lambda kind, ident, strict: ident)
    anchors = list(abstract_anchors(abstract)) + [a for a in anchors if a["where"] != "bib"]
    if hf.get("githubRepo"):
        by = hf.get("githubRepoAddedBy") or "?"
        got = _paper_ident(hf["githubRepo"])
        linked = got and any((_paper_ident(a["url"]) or ("", ""))[1].lower() == got[1].lower() for a in anchors)
        if got and (by != "auto" or linked or any(name_match(k, got[1].split("/", 1)[1]) for k in ks)):
            anchors.insert(0, {"url": hf["githubRepo"], "where": "hf", "context": "", "added_by": by})
    cands: dict[str, list[tuple[str, dict]]] = {"code": [], "data": []}
    for a in anchors:
        got = _paper_ident(a["url"])
        if not got:
            continue
        kind, ident = got
        # Another benchmark's link is not taken, unless it carries exactly this benchmark's name
        # (MedXpertQA's repository, also listed for its subset MedXpertQA-MM).
        if taken.get(ident.lower(), bid) != bid and key(ident.split("/", 1)[1]) not in ks:
            continue
        cands[kind].append((ident, a))

    def named(ident: str) -> str | None:
        owner, name = ident.split("/", 1)
        if any(name_match(k, name) for k in ks):
            return "name"
        if any(name_match(k, owner) for k in ks):
            return "owner"
        return None

    where_words = {"hf": "the Hugging Face paper page", "abstract": "the abstract", "comment": "the arXiv comments",
                   "front": "the paper's first page", "body": "the paper"}
    out: list[dict] = []
    for kind in ("code", "data"):
        if kind not in need:
            continue
        cs = cands[kind]
        noun = "repository" if kind == "code" else "dataset"
        ordered: list[tuple[str, str, str, bool]] = []          # (ident, from, match, strict)
        for i, a in cs:
            if named(i) == "name":
                ordered.append((i, _src(a), f"named like the benchmark, linked in {where_words[a['where']]}", False))
        owners = defaultdict(set)
        for i, a in cs:
            if named(i) == "owner":
                owners[i.split("/")[0].lower()].add(i.lower())
        for i, a in cs:
            if owners.get(i.split("/")[0].lower()) == {i.lower()}:
                ordered.append((i, _src(a), f"owner named like the benchmark, linked in {where_words[a['where']]}", False))
        if trusted:
            for i, a in cs:
                if a["where"] == "hf":
                    ordered.append((i, HF_PAPER, f"the Hugging Face paper page's repository (added by {a['added_by']})", True))
            for group, label in ((("abstract", "comment"), "the one {} in the abstract or arXiv comments"),
                                 (("front",), "the one {} on the paper's first page"),
                                 (("body",), "the one {} in a sentence saying the authors release it")):
                sel = [(i, a) for i, a in cs if a["where"] in group
                       and (a["where"] != "body" or OWN_RE.search(a.get("context", "")[-250:]))]
                distinct = {i.lower() for i, _ in sel}
                if len(distinct) == 1:
                    ordered.append((sel[0][0], PAPER_LINKS, label.format(noun), True))
                if distinct:
                    break
        if kind == "data":
            ordered += _cited_dataset(bench, hf, hf_sets, out, taken, trusted)
        seen = set()
        for ident, src, match, strict in ordered:
            if ident.lower() in seen or variant_of(ks, ident.split("/", 1)[1]) or \
                    (kind == "data" and not named(ident) == "name" and TRAIN_RE.search(ident.split("/", 1)[1])):
                continue
            seen.add(ident.lower())
            canon = check(kind, ident, strict)
            base = "https://github.com/" if kind == "code" else "https://huggingface.co/datasets/"
            # The canonical name (a renamed repository: openai/preparedness is now openai/frontier-evals)
            # must pass the same exclusions.
            if canon and _paper_ident(base + canon) and \
                    (taken.get(canon.lower(), bid) == bid or key(canon.split("/", 1)[1]) in ks):
                out.append({"url": base + canon, "kind": kind, "from": src, "match": match})
                break
    return out


def _src(a: dict) -> str:
    return HF_PAPER if a["where"] == "hf" else PAPER_LINKS


def paper_people(bench: dict, hf: dict, found: list[dict]) -> set[str]:
    """Keys of the accounts that are the paper's: owners of its repositories (found, the benchmark's,
    the HF page's), its HF organisation, its authors' HF accounts and names ("mandarjoshi", "ybisk")."""
    people = set()
    for l in found:
        if l["kind"] == "code":
            people.add(key(l["url"].split("/")[3]))
    for repo in (bench.get("repo"), (_paper_ident(hf.get("githubRepo") or "") or ("", ""))[1]):
        if repo and "/" in str(repo):
            people.add(key(str(repo).split("/")[0]))
    if (hf.get("organization") or {}).get("name"):
        people.add(key(hf["organization"]["name"]))
    for a in hf.get("authors") or []:
        if (a.get("user") or {}).get("user"):
            people.add(key(a["user"]["user"]))
        parts = [p for p in re.findall(r"[A-Za-z]+", a.get("name") or "")]
        if len(parts) >= 2:
            people.add(key(parts[0] + parts[-1]))
            people.add(key(parts[0][0] + parts[-1]))
    return {p for p in people if len(p) >= 3}


def owned_by(owner: str, people: set[str]) -> bool:
    """"osunlp" for "OSU-NLP-Group": one is the other or starts it (five letters at least)."""
    o = key(owner)
    return any(o == p or (min(len(o), len(p)) >= 5 and (o.startswith(p) or p.startswith(o))) for p in people)


def _cited_dataset(bench: dict, hf: dict, hf_sets: list[dict], found: list[dict], taken: dict[str, str],
                   trusted: bool = False) -> list[tuple[str, str, str, bool]]:
    """Datasets that cite the paper on Hugging Face, as candidates (ident, from, match, strict): named
    like the benchmark and owned by the paper's people (see paper_people), the exact name and the most
    downloaded first; then those whose owner is named like the benchmark and whose own name carries
    the benchmark's name or is a generic word ("data"), most downloaded first. A dataset
    of the benchmark's name uploaded by someone else (nielsr/simpleqa, HuggingFaceH4/IFBench,
    Voxel51/MedXpertQA) is a copy and is not taken."""
    ks = names(bench)
    people = paper_people(bench, hf, found)
    sets = {}
    for d in hf_sets:
        ident = d.get("id") or ""
        if "/" in ident and (taken.get(ident.lower(), bench["id"]) == bench["id"] or key(ident.split("/", 1)[1]) in ks) \
                and not d.get("private") and not d.get("disabled"):
            sets.setdefault(ident, d)
    out = []
    exact = sorted(((any(key(i.split("/", 1)[1]) == k for k in ks), d.get("downloads") or 0, i) for i, d in sets.items()
                    if any(name_match(k, i.split("/", 1)[1]) for k in ks) and owned_by(i.split("/")[0], people)), reverse=True)
    out += [(i, HF_PAPER, "cites the paper on Hugging Face, named like the benchmark, owned by the paper's authors", False)
            for _, _, i in exact]
    # MMMU/MMMU, ceval/ceval-exam, LoopsBench/data; not Mind2Act-World/Mind2Act-Mini-Assets or 4DCodeBench/Dataset-Synthetic.
    by_owner = sorted((((d.get("downloads") or 0), i) for i, d in sets.items()
                       if any(name_match(k, i.split("/")[0]) and (k in key(i.split("/", 1)[1]) or key(i.split("/", 1)[1]) in GENERIC)
                              for k in ks)), reverse=True)
    out += [(i, HF_PAPER, "cites the paper on Hugging Face, owner named like the benchmark", False) for _, i in by_owner]
    return out


def paper_trusted(bench: dict, hf: dict | None, abstract: dict | None, shared: bool) -> bool:
    """The paper carries the benchmark's name (title or abstract, not as a named version of it) and
    no other top-level benchmark has this paper."""
    if shared:
        return False
    title = (hf or {}).get("title") or (abstract or {}).get("title") or ""
    summary = (hf or {}).get("summary") or (abstract or {}).get("summary") or ""
    return paper_ok(bench, {"title": title, "abstract": summary})


class PaperReader:
    """Fetches (once; cached under data/raw/paper_links/) what `paper_finds` reads. arXiv requests go
    through the judge's shared throttle: one at a time, three seconds apart."""

    def __init__(self, root: Path = PAPER_CACHE, offline: bool = False):
        self.root, self.offline = Path(root), offline
        self.calls = Counter()
        self.failed = Counter()
        self.misses = 0          # reads that failed (now, or within the last 3 days): the answer is not final
        self.missed: set[str] = set()          # ... and what they were for (arXiv id, repository, dataset)

    # cache: <root>/<kind>/<arxiv id>.json  {"fetched", "ok", "data" | "error"}
    def _path(self, kind: str, ident: str, ext: str = ".json") -> Path:
        return self.root / kind / (ident.replace("/", "_") + ext)

    def _cached(self, kind: str, ident: str, max_age: float | None, fetcher):
        path = self._path(kind, ident)
        entry = common.read_json(path) if path.exists() else None
        if entry:
            try:
                age = (common.today() - dt.date.fromisoformat(entry.get("fetched", ""))).days
            except ValueError:
                age = 1e9
            if self.offline or (entry.get("ok") and (max_age is None or age < max_age)) \
                    or (not entry.get("ok") and age < entry.get("retry_days", 3)):
                if not entry.get("ok") and "retry_days" not in entry:
                    self.misses += 1
                    self.missed.add(ident)
                return entry
        if self.offline:
            self.misses += 1
            self.missed.add(ident)
            return None
        self.calls[kind] += 1
        try:
            entry = {"ok": True, "data": fetcher()}
        except FetchError as err:
            if err.status == 404:
                entry = {"ok": True, "data": None}
            else:
                self.failed[kind] += 1
                self.misses += 1
                self.missed.add(ident)
                entry = {"ok": False, "error": f"{err.status or ''} {err.note}".strip()[:200]}
        except _NoContent as err:
            entry = {"ok": False, "error": str(err), "retry_days": 90}
        entry = {"fetched": common.today().isoformat(), **entry}
        common.write_json(path, entry, indent=None)
        return entry

    @staticmethod
    def _hf_headers() -> dict:
        return {"Authorization": "Bearer " + os.environ["HF_TOKEN"]} if os.environ.get("HF_TOKEN") else {}

    def hf_paper(self, arxiv: str) -> dict | None:
        """The Hugging Face paper page (`githubRepo`, `githubRepoAddedBy`, `projectPage`, `organization`,
        `authors[].user.user`, `linkedDatasets` (the 4 most downloaded)); None when HF has no page."""
        e = self._cached("hf_paper", arxiv, 14, lambda: http_json(f"https://huggingface.co/api/papers/{arxiv}", self._hf_headers()))
        return (e or {}).get("data") if (e or {}).get("ok") else None

    def hf_datasets(self, arxiv: str) -> list[dict]:
        """Every dataset whose card cites the paper (`id`, `author`, `downloads`), descriptions dropped."""
        def get():
            rows = http_json(f"https://huggingface.co/api/datasets?filter=arxiv:{arxiv}&limit=200", self._hf_headers())
            return [{k: d.get(k) for k in ("id", "author", "downloads", "likes", "private", "disabled", "gated")}
                    for d in rows if isinstance(d, dict)]
        e = self._cached("hf_datasets", arxiv, 14, get)
        return ((e or {}).get("data") or []) if (e or {}).get("ok") else []

    def abstracts(self, ids: list[str]) -> dict[str, dict]:
        """{id: {"title", "summary", "comment"}} from the arXiv API, 50 ids a request."""
        out = {}
        missing = []
        for i in ids:
            e = common.read_json(self._path("arxiv_abs", i)) if self._path("arxiv_abs", i).exists() else None
            if e and e.get("ok"):
                out[i] = e["data"]
            else:
                missing.append(i)
        if self.offline:
            return out
        for n in range(0, len(missing), 50):
            chunk = missing[n:n + 50]
            self.calls["arxiv_abs"] += 1
            try:
                got = parse_abstracts(arxiv_get(f"https://export.arxiv.org/api/query?id_list={','.join(chunk)}&max_results={len(chunk)}"))
            except (FetchError, ET.ParseError) as err:
                self.failed["arxiv_abs"] += 1
                warn(f"  arxiv api: {len(chunk)} abstracts not read: {err}")
                continue
            for i in chunk:
                if i in got:
                    common.write_json(self._path("arxiv_abs", i), {"fetched": common.today().isoformat(), "ok": True,
                                                                  "data": got[i]}, indent=None)
                    out[i] = got[i]
        return out

    def github_repo(self, ident: str) -> dict | None:
        """GitHub's record of a repository (full name, fork and parent, description, homepage); None
        when it does not exist."""
        def get():
            d = http_json(f"https://api.github.com/repos/{ident}", common.github_headers())
            return {"full_name": d.get("full_name"), "fork": d.get("fork"), "parent": (d.get("parent") or {}).get("full_name"),
                    "description": d.get("description"), "homepage": d.get("homepage"), "stars": d.get("stargazers_count")}
        e = self._cached("github", ident.lower(), 14, get)
        return (e or {}).get("data") if (e or {}).get("ok") else None

    def github_readme(self, ident: str) -> str:
        def get():
            for name in ("README.md", "readme.md", "README.rst", "README"):
                try:
                    return common.fetch_text(f"https://raw.githubusercontent.com/{ident}/HEAD/{name}", tries=2, timeout=40)[:30000]
                except FetchError as err:
                    if err.status != 404:
                        raise
            return ""
        e = self._cached("github_readme", ident.lower(), 14, get)
        return ((e or {}).get("data") or "") if (e or {}).get("ok") else ""

    def hf_dataset(self, ident: str) -> dict | None:
        def get():
            d = http_json(f"https://huggingface.co/api/datasets/{ident}", self._hf_headers())
            return {"id": d.get("id"), "tags": [t for t in d.get("tags") or [] if isinstance(t, str)][:60],
                    "pretty_name": (d.get("cardData") or {}).get("pretty_name"), "description": (d.get("description") or "")[:3000],
                    "private": d.get("private"), "disabled": d.get("disabled")}
        e = self._cached("hf_dataset", ident.lower(), 14, get)
        return (e or {}).get("data") if (e or {}).get("ok") else None

    def checker(self, bench: dict, arxiv: str):
        """`check(kind, ident, strict)` for paper_finds: the candidate exists and is not a fork (a fork
        whose parent is named like the benchmark gives the parent); strict: it also names the
        benchmark or cites the paper (GitHub description or homepage, the opening of the README; HF tags or card)."""
        ks = [k for k in names(bench) if len(k) >= 4]

        def mentions(text: str) -> bool:
            return arxiv in text or any(k in key(text) for k in ks)

        def opening(readme: str) -> str:
            """The README's first 600 characters of text: its title and first lines, where a framework
            or a collection of evals ("lm-sys/FastChat", "microsoft/RD-Agent") does not name the benchmark."""
            text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>|\[!\[.*?\)\]\(.*?\)", " ", readme)
            return " ".join(text.split())[:600]

        def check(kind: str, ident: str, strict: bool) -> str | None:
            if kind == "code":
                info = self.github_repo(ident)
                if not info or not info.get("full_name"):
                    return None
                if info.get("fork"):
                    parent = info.get("parent") or ""
                    if "/" in parent and any(name_match(k, parent.split("/", 1)[1]) for k in names(bench)):
                        return parent if self.github_repo(parent) else None
                    return None
                if strict and not mentions(" ".join(str(info.get(f) or "") for f in ("full_name", "description", "homepage"))) \
                        and not mentions(opening(self.github_readme(info["full_name"]))):
                    return None
                return info["full_name"]
            info = self.hf_dataset(ident)
            if not info or not info.get("id") or info.get("private") or info.get("disabled"):
                return None
            if strict and f"arxiv:{arxiv}" not in info.get("tags", []) and \
                    not mentions(" ".join(str(info.get(f) or "") for f in ("id", "pretty_name", "description"))):
                return None
            return info["id"]
        return check

    def paper_anchors(self, arxiv: str) -> tuple[list[dict], str]:
        """(links in the paper, where they were read): the raw arXiv HTML (kept gzipped), else the
        paper text the judge has cached, else the PDF's text (kept gzipped)."""
        html_path = self._path("arxiv_html", arxiv, ".html.gz")
        if html_path.exists():
            return html_anchors(gzip.decompress(html_path.read_bytes()).decode("utf-8", "replace")), "arxiv html"

        def get_html():
            body = arxiv_get(f"https://arxiv.org/html/{arxiv}")
            if b"ltx_" not in body:
                raise _NoContent("no HTML version of the paper")
            html_path.parent.mkdir(parents=True, exist_ok=True)
            html_path.write_bytes(gzip.compress(body))
            return {"bytes": len(body)}
        e = self._cached("arxiv_html", arxiv, None, get_html)
        if e and e.get("ok") and e.get("data") and html_path.exists():
            return html_anchors(gzip.decompress(html_path.read_bytes()).decode("utf-8", "replace")), "arxiv html"
        # The judge's cached paper text (read only): URLs written out in footnotes survive in it.
        from bp.judge import packets
        judge = packets.Cache(offline=True)
        for url in (f"https://arxiv.org/html/{arxiv}", f"https://arxiv.org/pdf/{arxiv}"):
            got = judge.get(url)
            if got and got.get("ok") and got.get("text"):
                return text_anchors(got["text"]), "judge cache " + got.get("via", "")
        pdf_path = self._path("arxiv_pdf", arxiv, ".txt.gz")
        if pdf_path.exists():
            return text_anchors(gzip.decompress(pdf_path.read_bytes()).decode("utf-8", "replace")), "arxiv pdf"

        def get_pdf():
            body = arxiv_get(f"https://arxiv.org/pdf/{arxiv}")
            text = packets.drop_references(packets.pdf_to_text(body)) if body[:4] == b"%PDF" else ""
            if len(text) < 2000:
                raise _NoContent("the PDF gave no text")
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(gzip.compress(text.encode()))
            return {"chars": len(text)}
        e = self._cached("arxiv_pdf", arxiv, None, get_pdf)
        if e and e.get("ok") and pdf_path.exists():
            return text_anchors(gzip.decompress(pdf_path.read_bytes()).decode("utf-8", "replace")), "arxiv pdf"
        return [], "nothing"


class _NoContent(Exception):
    """The address answered, but holds nothing to read (no HTML version, a PDF without text)."""


def http_json(url: str, headers: dict | None = None):
    return json.loads(common.fetch(url, headers=headers, tries=3, timeout=40))


def arxiv_get(url: str) -> bytes:
    from bp.judge import packets
    return packets._arxiv(url)


def parse_abstracts(body: bytes) -> dict[str, dict]:
    out = {}
    root = ET.fromstring(body)
    for e in root.findall(f"{ATOM}entry"):
        ident = re.sub(r"v\d+$", "", (e.findtext(f"{ATOM}id") or "").rsplit("/abs/", 1)[-1])
        if not re.fullmatch(r"\d{4}\.\d{4,5}", ident):
            continue
        out[ident] = {"title": " ".join((e.findtext(f"{ATOM}title") or "").split()),
                      "summary": " ".join((e.findtext(f"{ATOM}summary") or "").split()),
                      "comment": " ".join((e.findtext("{http://arxiv.org/schemas/atom}comment") or "").split())}
    return out


def bench_arxiv(bench: dict, row: dict | None) -> str | None:
    if bench.get("arxiv"):
        return re.sub(r"v\d+$", "", str(bench["arxiv"]))
    for l in (bench.get("links") or []) + list((row or {}).get("links") or []):
        c = classify(l.get("url") or "")
        if c and c[0] == "paper" and l.get("kind") != "leaderboard":
            return c[2]
    return None


def paper_need(bench: dict, row: dict | None) -> set[str]:
    """Kinds the benchmark lacks: no repository and no dataset among its own links and those other
    sources found (links found from its paper earlier do not count: they are decided again)."""
    links = [l for l in bench.get("links") or [] if l.get("found") not in PAPER_SOURCES and l.get("kind") != "leaderboard"]
    links += [l for l in (row or {}).get("links") or [] if l.get("from") not in PAPER_SOURCES]
    need = set()
    if not any(re.search(r"github\.com/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", l.get("url") or "", re.I) for l in links):
        need.add("code")
    if not any(re.search(r"huggingface\.co/datasets/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", l.get("url") or "", re.I) for l in links):
        need.add("data")
    return need


def run_papers(benches: list[dict], out_path: Path, limit: int, order: list[str] | None, reader: PaperReader,
               quiet: bool = False, only: str | None = None, redo: bool = False) -> dict:
    """Sources 6 and 7 for at most `limit` due benchmarks, most important first. Stores every 20."""
    today = common.today().isoformat()
    cutoff = (common.today() - dt.timedelta(days=PAPER_RECHECK_DAYS)).isoformat()
    rows = common.by_id(common.read_jsonl(out_path))
    top = [b for b in benches if not b.get("parent") or b.get("relation") in ("version", "subset")]
    by_arxiv = defaultdict(set)
    for b in top:
        a = bench_arxiv(b, rows.get(b["id"]))
        if a:
            by_arxiv[a].add(b["id"])
    taken: dict[str, str] = {}
    for b in top:
        for ident in (b.get("repo"), b.get("hf_dataset")):
            if ident:
                taken.setdefault(str(ident).lower(), b["id"])
        for l in (rows.get(b["id"]) or {}).get("links") or []:
            c = classify(l["url"])
            if c and c[0] != "paper":
                taken.setdefault(c[2].lower(), b["id"])
    rank = {bid: n for n, bid in enumerate(order or [])}
    due = []
    for b in top:
        row = rows.get(b["id"])
        arxiv = bench_arxiv(b, row)
        if not arxiv:
            continue
        if only:
            if only in names(b):
                due.append(b)
            continue
        if not paper_need(b, row):
            continue
        if not redo and row and row.get("paper_arxiv") == arxiv and (row.get("paper_checked") or "") >= cutoff:
            continue
        due.append(b)
    due.sort(key=lambda b: (rank.get(b["id"], len(rank)), b["id"]))
    todo = due[:max(0, limit)]
    say(f"papers: {len(due)} benchmarks with a paper lack a repository or dataset and are due; reading {len(todo)}")
    counts = Counter()
    started = time.time()

    def store():
        common.write_jsonl(out_path, list(rows.values()))

    for n in range(0, len(todo), 20):
        chunk = todo[n:n + 20]
        ids = [bench_arxiv(b, rows.get(b["id"])) for b in chunk]
        abstracts = reader.abstracts(sorted(set(ids)))
        with ThreadPoolExecutor(max_workers=4) as pool:
            hfs = list(pool.map(reader.hf_paper, ids))
            sets = list(pool.map(lambda pair: reader.hf_datasets(pair[1]) if "data" in paper_need(pair[0], rows.get(pair[0]["id"])) else [],
                                 zip(chunk, ids)))
        for b, arxiv, hf, hf_sets in zip(chunk, ids, hfs, sets):
            bid = b["id"]
            start = reader.misses
            row = rows.get(bid) or {"id": bid, "links": [], "tried": []}
            need = paper_need(b, row)
            trusted = paper_trusted(b, hf, abstracts.get(arxiv), len(by_arxiv[arxiv]) > 1)
            check = reader.checker(b, arxiv)
            found = paper_finds(b, need, hf, hf_sets, abstracts.get(arxiv), [], trusted, taken, check)
            via = "hf + abstract"
            if need - {l["kind"] for l in found}:
                anchors, via = reader.paper_anchors(arxiv)
                found = paper_finds(b, need, hf, hf_sets, abstracts.get(arxiv), anchors, trusted, taken, check)
            counts["read"] += 1
            counts["read the paper's links"] += via != "hf + abstract"
            # Something could not be read (HF, arXiv, GitHub): keep what was found, withdraw nothing,
            # and leave the benchmark due so the next run reads it again.
            complete = reader.misses == start and arxiv not in reader.missed and arxiv in abstracts
            counts["incomplete"] += not complete
            # Earlier finds from the paper are decided again; one found now replaces it, none keeps it.
            own = [l for l in b.get("links") or [] if not l.get("found")]
            earlier = list(row.get("links") or [])
            links = merge([l for l in earlier if l.get("from") not in PAPER_SOURCES], found, own)
            kinds = {l["kind"] for l in links}
            if not (redo and complete):        # a rule change (--paper-redo) may withdraw an earlier find
                links += [l for l in earlier if l.get("from") in PAPER_SOURCES and l["kind"] not in kinds]
            row["links"] = links
            known = {l["url"] for l in earlier}
            new = [l for l in links if l["url"] not in known]
            for l in new:
                counts["found " + l["kind"]] += 1
                taken.setdefault(_paper_ident(l["url"])[1].lower(), bid)
            if complete:
                row["tried"] = [s for s in SOURCES if s in (row.get("tried") or []) or s in PAPER_SOURCES]
                row["paper_checked"], row["paper_arxiv"] = today, arxiv
            rows[bid] = row
            if new:
                say(f"  {bid} {b['name']} ({arxiv}): " + ", ".join(f"{l['kind']} {l['url']} ({l['match']})" for l in new))
            elif not quiet:
                say(f"  {bid} {b['name']} ({arxiv}): nothing that is surely its own ({via}, trusted={trusted})")
        store()
    store()
    mins = max(1e-9, (time.time() - started) / 60)
    res = {"due": len(due), "read": counts["read"], "found code": counts["found code"], "found data": counts["found data"],
           "read the paper's links": counts["read the paper's links"], "incomplete (read again next run)": counts["incomplete"],
           "requests": dict(reader.calls),
           "failed": dict(reader.failed), "minutes": round(mins, 1), "per minute": round(counts["read"] / mins, 1)}
    say(f"papers: read {res['read']}: {res['found code']} repositories and {res['found data']} datasets found; "
        f"{res['per minute']} benchmarks a minute")
    return res


# ------------------------------------------------------------------ main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m bp.links", description=__doc__.splitlines()[0])
    ap.add_argument("--state-dir", type=Path, default=common.STATE)
    ap.add_argument("--limit", type=int, default=None, help="look up at most N benchmarks")
    ap.add_argument("--search-limit", type=int, default=SEARCH_LIMIT, help=f"at most N arXiv title searches (default {SEARCH_LIMIT})")
    ap.add_argument("--only", metavar="NAME", help="look up this benchmark now, whether due or not")
    ap.add_argument("--quiet", action="store_true", help="print only what was found and the RESULT line")
    ap.add_argument("--paper-limit", type=int, default=None,
                    help=f"read the paper of at most N benchmarks that have one but lack a repository or dataset (default {PAPER_LIMIT})")
    ap.add_argument("--paper-only", action="store_true", help="only sources 6-7 (the benchmark's own paper)")
    ap.add_argument("--order", type=Path, help="file of benchmark ids, most important first, for the paper sources")
    ap.add_argument("--paper-redo", action="store_true", help="read papers again even if read within 30 days (after a rule change)")
    args = ap.parse_args(argv)
    state: Path = args.state_dir
    out_path = state / "found_links.jsonl"
    today = common.today().isoformat()
    cutoff = (common.today() - dt.timedelta(days=RECHECK_DAYS)).isoformat()
    common.load_env()

    pool = priority.load(state)
    benches = pool["benchmarks"]
    if not benches:
        warn(f"{state / 'benchmarks.jsonl'} is missing or empty: nothing to do")
        return 1
    paper_limit = PAPER_LIMIT if args.paper_limit is None else args.paper_limit

    def papers_stage() -> dict:
        if paper_limit <= 0:
            return {}
        if args.order:
            order = [l.strip() for l in args.order.read_text().splitlines() if l.strip()]
        else:
            keys = attention(benches, state)
            order = sorted(keys, key=keys.get)
        return run_papers(benches, out_path, paper_limit, order, PaperReader(), args.quiet,
                          key(args.only) if args.only else None, args.paper_redo)

    if args.paper_only:
        res = papers_stage()
        say("RESULT " + json.dumps({"attempted": res.get("read", 0), "ok": res.get("found code", 0) + res.get("found data", 0),
                                    "failed": sum((res.get("failed") or {}).values()), "papers": res}))
        return 0
    old = common.by_id(common.read_jsonl(out_path))

    # Lacking: nothing to read from the benchmark's own links (those found here earlier do not count).
    profiles = pool["profiles"]
    gaps = {bid for bid, p in profiles.items()
            if common.needs_sources(p) or (p.get("include") == "yes" and p.get("evidence") == {})}
    gaps.update(bid for bid, r in pool["reviews"].items() if r.get("gap"))
    gaps.update(r["id"] for r in common.read_jsonl(state / "priority.jsonl") if r.get("follow_up"))
    # Only top-level priorities are persisted. Compute edition gaps from their own results.
    mentions = priority.mentions(pool)
    priority.prepare_scores(pool, mentions, common.today())
    gaps.update(r["id"] for r in priority.assessments(pool, mentions, common.today(), children=True)
                if r.get("follow_up"))
    recovery_cutoff = (common.today() - dt.timedelta(days=3)).isoformat()
    only = key(args.only) if args.only else None
    lacking = []
    for b in benches:
        if b.get("parent"):
            if b.get("relation") not in ("version", "subset"):
                continue
            if not profiles.get(b["id"], {}).get("edition"):
                gaps.add(b["id"])
        mine = {l["url"] for l in (old.get(b["id"]) or {}).get("links") or []}
        own = [l for l in b.get("links") or [] if l["url"] not in mine]
        if (only and only in names(b)) or not has_something(own) or b["id"] in gaps:
            lacking.append(b)

    def due(b: dict) -> tuple[bool, bool]:
        """(the cheap sources are due, the search is due)."""
        if only:
            hit = only in names(b)
            return hit, hit
        row = old.get(b["id"])
        if not row:
            return True, True
        stale = last_checked(row) <= recovery_cutoff if b["id"] in gaps else last_checked(row) < cutoff
        return stale, stale or SEARCH not in (row.get("tried") or [])

    todo = [(b, *due(b)) for b in lacking]
    todo = [t for t in todo if t[1] or t[2]]
    if args.limit is not None:
        todo = todo[:args.limit]
    say(f"{len(lacking)} benchmarks need sources; {len(todo)} are due a look-up")

    adapter_rows = {(r.get("sheet"), r.get("row")): r for r in (common.read_json(state / "adapter.json") or {}).get("rows") or []}
    status = common.by_id(common.read_jsonl(state / "harbor_status.jsonl"))
    hub = {h["slug"]: h for h in (common.read_json(state / "harbor.json") or {}).get("hub") or [] if isinstance(h, dict)}
    radar = Radar.load() if any(t[1] for t in todo) else Radar()
    counters = Counter()

    # Sources 1-3 (files on disk) and the project pages they point to.
    cands: dict[str, dict[str, list[dict]]] = {}
    tried: dict[str, list[str]] = {}
    pages_of: dict[str, list[str]] = {}
    for b, cheap, _ in todo:
        if not cheap:
            continue
        st = status.get(b["id"]) or {}
        verify: list = []
        c = {RADAR: radar.lookup(b, verify) if radar.ok else []}
        rows = [adapter_rows.get((r.get("sheet"), r.get("row"))) for r in (st.get("adapter_rows") or ([st["adapter_row"]] if st.get("adapter_row") else []))]
        c[ADAPTER], extra = adapter_lookup(b, [r for r in rows if r])
        c[HUB] = hub_lookup(b, [e["ref"] for e in st.get("evidence") or [] if e.get("kind") == "hub"], hub)
        cands[b["id"]] = c
        tried[b["id"]] = [s for s in (RADAR, ADAPTER, HUB) if s != RADAR or radar.ok]
        pages_of[b["id"]] = candidate_pages(b, extra)

    # Project pages, only for benchmarks the files left without a paper or a repository.
    def wants_page(bid: str) -> bool:
        kinds = {classify(x["url"])[0] for xs in cands[bid].values() for x in xs if classify(x["url"])}
        return bool(pages_of[bid]) and not ({"paper", "code"} <= kinds)

    page_jobs = [(bid, u) for bid in cands if wants_page(bid) for u in pages_of[bid]]
    texts: dict[tuple[str, str], str | None] = {}

    def fetch_page(job):
        try:
            return job, read_page(job[1])
        except (FetchError, ValueError) as err:
            return job, None

    if page_jobs:
        say(f"reading {len(page_jobs)} project pages")
        with ThreadPoolExecutor(max_workers=8) as pool:
            for job, text in pool.map(fetch_page, page_jobs):
                texts[job] = text
    bench_of = {b["id"]: b for b, *_ in todo}
    for bid in cands:
        got = [(u, texts.get((bid, u))) for u in pages_of[bid] if (bid, u) in texts]
        cands[bid][PAGE] = [x for u, t in got if t for x in page_links(bench_of[bid], t)]
        counters["pages read"] += sum(1 for _, t in got if t)
        counters["pages failed"] += sum(1 for _, t in got if t is None)
        if got and any(t is not None for _, t in got):
            tried[bid].append(PAGE)
        elif not pages_of[bid] or not wants_page(bid):
            tried[bid].append(PAGE)        # nothing to read there: that counts as looked at

    # Check name-found papers in one batch: title and abstract must carry the benchmark's name.
    ax = Arxiv()
    need = sorted({classify(x["url"])[2] for c in cands.values() for xs in c.values() for x in xs
                   if classify(x["url"]) and classify(x["url"])[0] == "paper"})
    papers = ax.papers(need) if need else {}
    if need:
        say(f"checked {len(papers)} of {len(need)} papers against arXiv")

    results: dict[str, dict] = {}
    for bid, c in cands.items():
        b = bench_of[bid]
        earlier = {x["url"] for x in (old.get(bid) or {}).get("links") or []}
        own = [l for l in b.get("links") or [] if l["url"] not in earlier]
        found: list[dict] = []
        for src in (RADAR, ADAPTER, HUB, PAGE):
            found = merge(found, finish(c.get(src) or [], src, b, papers), own)
        results[bid] = {"id": bid, "checked": today, "links": found, "tried": list(tried[bid])}

    def store() -> None:
        rows = dict(old)
        for bid, row in results.items():
            rows[bid] = combine(old.get(bid), row, cutoff)
        common.write_jsonl(out_path, list(rows.values()))

    store()

    # Source 5: arXiv title search, for what is still without a paper, a repository or a dataset.
    order = attention([t[0] for t in todo], state)
    titles = {c["rid"]: c["title"] for c in common.read_jsonl(resolve.candidate_file(state))
              if any(link.get("kind") == "paper" for link in c.get("links", []))}
    pending = []
    for b, cheap, search in todo:
        bid = b["id"]
        if not search:
            continue
        if bid in results and results[bid]["links"]:
            continue
        if bid not in results:           # only the search is due: keep what the row has
            prev = old.get(bid) or {}
            if prev.get("links"):
                continue
            results[bid] = {"id": bid, "checked": prev.get("checked") or today, "links": [], "tried": list(prev.get("tried") or [])}
        title = paper_query(b, titles)
        if not title:
            results[bid]["tried"].append(SEARCH)
            results[bid]["search"] = "name too common to search"
            counters["not searched: common name"] += 1
            continue
        pending.append((b, title))
    pending.sort(key=lambda item: order[item[0]["id"]])
    searched = 0
    for b, title in pending[:max(0, args.search_limit)]:
        bid = b["id"]
        q = search_name(title)
        try:
            got, total = ax.search_title(q)
        except (FetchError, ET.ParseError) as err:
            counters["searches failed"] += 1
            warn(f"  search {b['name']!r}: {err}")
            continue
        searched += 1
        if title != b["name"]:
            got = [p for p in got if key(p["title"]) == key(title)]
        paper, why = choose_paper(b["name"], got, b.get("published"))
        if paper and not (paper.get("category", "") in AI_CATEGORIES
                          and EVAL_WORDS.search(paper["title"] + " " + paper.get("abstract", ""))):
            paper, why = None, f"the one title match ({paper['id']}, {paper.get('category')}) is not an AI evaluation paper"
        results[bid]["tried"].append(SEARCH)
        results[bid]["checked"] = today
        if paper:
            results[bid]["links"] = [{"url": f"https://arxiv.org/abs/{paper['id']}", "kind": "paper", "from": SEARCH,
                                      "match": why, "title": paper["title"][:200]}]
            say(f"  {bid} {b['name']} -> {paper['id']} {paper['title'][:90]!r}")
        elif not args.quiet:
            say(f"  {bid} {b['name']}: {why} ({total} titles)")
        if searched % 20 == 0:
            store()
    counters["searches left for later runs"] = max(0, len(pending) - args.search_limit)
    store()

    final = common.by_id(common.read_jsonl(out_path))
    by_source = Counter()
    for bid, row in results.items():
        if row["links"]:
            by_source[row["links"][0]["from"]] += 1
            if row["links"][0]["from"] != SEARCH:      # search finds were printed as they came
                say(f"  {bid} {bench_of[bid]['name']}: "
                    + ", ".join(f"{l['kind']} {l['url']} ({l['from']})" for l in row["links"]))
    lacking_ids = {b["id"] for b in lacking}
    still = sum(1 for bid in lacking_ids if not (final.get(bid) or {}).get("links"))
    result = {"attempted": len(results), "ok": sum(1 for r in results.values() if r["links"]),
              "failed": counters["pages failed"] + counters["searches failed"] + ax.failed,
              "lacking": len(lacking), "looked up": len(results), "found by source": dict(by_source),
              "with found links": sum(1 for bid in lacking_ids if (final.get(bid) or {}).get("links")),
              "still nothing": still, "arxiv searches": searched, "arxiv calls": ax.calls,
              "pages read": counters["pages read"], "pages failed": counters["pages failed"],
              "not searched: common name": counters["not searched: common name"],
              "searches left for later runs": counters["searches left for later runs"]}
    say(f"looked up {len(results)}: found something for {result['ok']} {dict(by_source)}; "
        f"{still} of {len(lacking)} still have nothing")
    result["papers"] = papers_stage()
    say("RESULT " + json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
