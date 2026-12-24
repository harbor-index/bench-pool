"""Stage resolve: decide what "one benchmark" is.

Two steps, both run by `python3 -m bp.resolve`:

1. Candidates (`data/work/candidates.jsonl`). A faithful port of the first version's
   `scripts/candidates.py`: every Radar snapshot record and every record of our own
   connectors passes a cheap word rule or a traction bar, records about the same work are
   merged (same arXiv id, same long title, a shared code/data/paper link), and every
   leaderboard entry, model-card benchmark, Harbor Hub dataset and Adapter List row is
   added. Record ids (`rid`) are the first version's ids (`arxiv-...`, `r-...`, `lb-...`,
   `al-...`, `hub-...`) so its 9,966 screen results still match.

2. Benchmarks (`data/state/benchmarks.jsonl`). Every candidate the screen called a
   benchmark, plus every Adapter List row, grouped into benchmarks:

   - Same benchmark: two names are the same benchmark when they give the same key
     (`name_key`: letters and digits only, Greek spelled out, "+" spelled "plus", a
     trailing "benchmark"/"leaderboard" word, a "v" before a version and a trailing ".0"
     dropped), or when `data/aliases.json` says so. A Harbor Hub dataset is keyed by its
     screen name as well as its slug, because the slug is often abbreviated.
   - Parent and child: a name is a child of another benchmark's name when it is that
     name plus a version number (`version`), a qualifier in parentheses, a qualifier
     after a spaced dash or a colon, or a closed split word such as Verified, Lite, Hard
     (`subset`; `port` when the qualifier says Harbor/port/adapter), AND there is
     corroboration: a shared arXiv id, GitHub owner, Hugging Face organisation, Harbor
     Hub organisation or project web domain, the same leaderboard source listing both, or
     a parent name that is distinctive rather than a generic word. Any other trailing
     word ("SWE-Bench Pro", "SWE-bench Live") leaves two separate benchmarks. Children
     always point at a top-level benchmark.
   - Judgement calls no rule can make live in `data/families.json`.
   - Existing paper and dataset links help disambiguate names. Discovered links come after
     the benchmark's own links and carry `"found": "<source>"`.

   Permanent ids come from `data/ids.json` (record ids first, then the first version's
   name keys). When one group holds several old ids, the oldest stays and the others go to
   `merged`. When one old id is claimed by several groups (the first version wrongly
   merged them), the group holding its old lead record keeps it; the others get their
   other old ids or new ones.

`python3 -m bp.resolve --seed-screen` converts the first version's `data/labels.jsonl` into
`data/state/screen.jsonl`. `python3 -m bp.resolve --explain "<name>"` shows how a name was
resolved. `--dry-run` computes everything and writes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from bp import common

DATA = common.DATA
SNAPSHOTS = common.RAW / "snapshots"
SOURCE_DIRS = [common.SOURCES, common.RAW / "sources"]
LABELS = DATA / "labels.jsonl"
SCREEN = common.STATE / "screen.jsonl"
ALIASES = DATA / "aliases.json"
FAMILIES = DATA / "families.json"
FOUND = common.STATE / "found_links.jsonl"     # written by bp/links.py

SUMMARY_CANDIDATE = 1500
SUMMARY_BENCHMARK = 600

# ---------------------------------------------------------------- candidate rules (ported)

# A record tagged benchmark/evaluation AND either tagged agentic or with an agent word in its title.
AGENT_TITLE_RE = re.compile(
    r"\bagents?\b|agentic|tool[- ](use|call|calling)|function[- ]calling|computer[- ]use|"
    r"\bGUI\b|web navigation|browser|\bterminal\b|\bMCP\b|long[- ]horizon|embodied|"
    r"repository[- ]level|\bSWE[- ]|deep research",
    re.I,
)
# Or a benchmark-tagged record that people have noticed: any one of these on the record itself.
TRACTION = {"upvotes": 10, "stars": 100, "citations": 10, "likes": 20, "downloads": 5000}
ARXIV_RE = re.compile(r"(?:arxiv\.org/(?:abs|pdf|html)/|arxiv[.:]|huggingface\.co/papers/)(\d{4}\.\d{4,5})", re.I)
ARXIV_RE_V1 = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv[.:]|huggingface\.co/papers/)(\d{4}\.\d{4,5})", re.I)
SOURCE_RANK = {  # which record supplies the title and summary
    "arXiv": 0, "Hugging Face Papers": 1, "XBsleepy": 2, "Semantic Scholar": 3, "OpenAlex": 4,
    "DataCite": 5, "Crossref": 6, "First-party feed": 7, "GitHub": 8, "GitHub Organization": 8,
    "GitHub Release": 9, "Hugging Face": 9, "Kaggle Dataset": 10, "Zenodo": 10,
    "arXiv API": 0, "HF Daily Papers": 1, "GitHub search": 8, "HF Datasets": 9,
}
# Hub datasets that are training sets or demos, by slug.
HUB_NOT_EVAL = re.compile(r"(?:^|[-_/])(?:train|training|sft|rl|dpo|hello[-_]world|sample|demo|smoke|debug)(?:[-_/]|$|\d)", re.I)
# Origin order for choosing a group's lead record (the first version's ORIGIN_ORDER).
ORIGIN_RANK = {"radar": 0, "own": 0, "adapter_list": 1, "leaderboard": 2, "harbor": 3}


def has_traction(rec: dict) -> bool:
    metrics = rec.get("metrics") or {}
    return any(isinstance(metrics.get(k), (int, float)) and metrics[k] >= bar for k, bar in TRACTION.items())


def passes_rules(rec: dict) -> tuple[bool, bool]:
    """(kept, kept only on traction) for one snapshot or connector record."""
    cats = rec.get("categories") or []
    tags = rec.get("source_tags") or []
    title = (rec.get("title") or "").strip()
    if "catalog_candidate" in cats and "benchmark" in cats:
        return True, False
    if "benchmark" in cats and rec.get("source") in {"arXiv API", "HF Datasets", "GitHub search"}:
        if re.search(r"\b(llms?|vlms?|language models?|multimodal|generative ai|llm-benchmark)\b",
                     title + " " + (rec.get("summary") or ""), re.I):
            return True, False
    if "agentic" in cats or any(t.startswith("xbsleepy:") for t in tags):
        return ("benchmark" in cats or "evaluation" in cats), False
    if "benchmark" in cats and AGENT_TITLE_RE.search(title):
        return True, False
    if "benchmark" in cats and has_traction(rec):
        return True, True
    return False, False


def arxiv_id(record: dict) -> str | None:
    """The first version's rule, unchanged (it decides record ids)."""
    for text in (record.get("url") or "", str(record.get("source_id") or "")):
        match = ARXIV_RE_V1.search(text)
        if match:
            return match.group(1)
    if record.get("source") == "arXiv" and re.fullmatch(r"\d{4}\.\d{4,5}", str(record.get("source_id") or "")):
        return str(record["source_id"])
    return None


def norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.lower())


def norm_url(url: str) -> str:
    url = re.sub(r"^https?://(www\.)?", "", url.strip().lower())
    return re.sub(r"(\.git)?/*$", "", url)


def link_kind(url: str) -> str:
    u = url.lower()
    if "arxiv.org" in u or "doi.org" in u or "openreview.net" in u or "huggingface.co/papers" in u \
            or "semanticscholar.org" in u or "openalex.org" in u:
        return "paper"
    if "github.com" in u or "gitlab.com" in u:
        return "code"
    if "huggingface.co/datasets" in u or "kaggle.com" in u or "zenodo.org" in u:
        return "data"
    return "web"


def record_hash(rec: dict) -> str:
    return "r-" + hashlib.sha1(norm_url(rec.get("url") or rec["title"]).encode()).hexdigest()[:10]


class Groups:
    """Union-find over string keys."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, key: str) -> str:
        self.parent.setdefault(key, key)
        while self.parent[key] != key:
            self.parent[key] = self.parent[self.parent[key]]
            key = self.parent[key]
        return key

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


# ---------------------------------------------------------------- names and keys

def norm_name(name: str) -> str:
    """The first version's key: lower-case letters and digits, Greek and other letters spelled out."""
    out = []
    for ch in (name or "").replace("²", "2").replace("³", "3").replace("+", " plus "):
        plain = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()
        if not plain and ch.isalpha():
            plain = (unicodedata.name(ch, "").split() or [""])[-1]
        out.append(plain)
    return re.sub(r"[^a-z0-9]+", "", "".join(out).lower())


def _old_rules(name: str) -> str:
    s = name.strip()
    s = re.sub(r"\s+\(?(benchmark|leaderboard)\)?$", "", s, flags=re.I)
    s = re.sub(r"(?<![A-Za-z])v(?=\d)", "", s, flags=re.I)
    s = re.sub(r"(\d)\.0\b", r"\1", s)
    return norm_name(s)


def _new_rules(name: str) -> str:
    s = (name or "").strip().replace("’", "'")
    s = re.sub(r"\s+\(?(benchmark|leaderboard)\)?$", "", s, flags=re.I)
    s = re.sub(r"(?<![A-Za-z])v(?=\d)", "", s, flags=re.I)
    s = re.sub(r"(?<![\d.])(\d+)\.0$", r"\1", s)
    s = common.name_parts(s).replace("&", " and ")
    # "Long-Horizon Terminal-Bench (LHTB)": an acronym of the name in parentheses is the same name.
    m = re.match(r"^(.*\S)\s*\(([^()\s]+)\)$", s)
    if m and abbreviates(m.group(2), m.group(1)) and norm_name(m.group(2)) != norm_name(m.group(1)):
        s = m.group(1)
    return norm_name(s)


class Keys:
    """Name keys, old (for looking up the first version's ids) and new (for grouping)."""

    def __init__(self, aliases: dict[str, str] | None = None) -> None:
        aliases = aliases or {}
        self.old_alias = {_old_rules(a): _old_rules(b) for a, b in aliases.items()}
        self.new_alias = {_new_rules(a): _new_rules(b) for a, b in aliases.items()}
        self.keep = set(aliases.values())

    def old(self, name: str) -> str:
        k = _old_rules(name)
        return self.old_alias.get(k, k)

    def new(self, name: str) -> str:
        k = _new_rules(name)
        return self.new_alias.get(k, k)


def load_aliases(path: Path = ALIASES) -> dict[str, str]:
    return (common.read_json(path, {}) or {}).get("same_benchmark", {})


FAMILY_DROP = re.compile(r"\([^)]*\)|\b(?:v?\d+(?:[.\-]\d+)*[a-z]?|verified|lite|mini|hard|easy|full|val|subset|split|"
                         r"diamond|private|public|sample|cpu only|leaderboard|benchmark|bench)\b", re.I)


def family_key(name: str, keys: Keys) -> str:
    """The first version's family key, used only to decide which Hub datasets become candidates."""
    s = re.sub(r"(?i)bench", " bench ", name.replace("’", "'"))
    s = FAMILY_DROP.sub(" ", s)
    return keys.old(re.sub(r"\s+", " ", s).strip() or name)


# ---------------------------------------------------------------- parents and children

# Words that, alone after a benchmark's name, name a split of it.
SPLIT_WORDS = {"verified", "lite", "mini", "hard", "easy", "full", "diamond", "extended", "private", "public",
               "test", "dev", "val", "validation", "subset", "split", "small", "tiny", "sample", "hardest", "core"}
VERSION_WORDS = {"preview", "beta", "alpha"}
PORT_WORDS = re.compile(r"\b(harbor|port|ported|adapter|adapted|adaptation)\b", re.I)
# Parent names that are ordinary words: a child needs evidence beyond the name.
GENERIC = {"math", "code", "coding", "agent", "agents", "science", "reasoning", "arena", "chat", "search", "browse",
           "web", "bench", "eval", "evals", "test", "tests", "tool", "tools", "memory", "vision", "video", "game",
           "games", "safety", "finance", "medical", "legal", "health", "research", "deep", "data", "world", "life",
           "task", "tasks", "exam", "quiz", "story", "chess", "go", "puzzle", "puzzles", "physics", "chemistry",
           "biology", "language", "logic", "planning", "spider", "atlas", "frontier", "open", "live", "pro",
           "general", "multi", "simple", "real", "human", "long", "context", "image", "audio", "speech", "robot",
           "time", "lego", "pace", "race", "vibe", "sea", "arc", "ant", "probe", "saber", "argus", "litmus", "jarvis",
           "apex", "mme", "rle", "nim", "gaia", "hive", "loop", "pulse", "nova", "echo", "flow", "core", "edge"}
# Domains that host many unrelated projects: sharing one says nothing.
SHARED_HOSTS = {"llm-stats.com", "epoch.ai", "artificialanalysis.ai", "github.com", "gitlab.com", "huggingface.co",
                "arxiv.org", "doi.org", "semanticscholar.org", "openalex.org", "openreview.net",
                "harborframework.com", "kaggle.com", "zenodo.org", "figshare.com", "x.com", "twitter.com",
                "youtube.com", "medium.com", "substack.com", "paperswithcode.com", "google.com", "notion.site",
                "openml.org", "githubusercontent.com", "opencompass.org.cn", "aclanthology.org", "neurips.cc", "openai.com", "anthropic.com",
                "microsoft.com", "googleblog.com", "deepmind.google", "linkedin.com", "reddit.com", "wikipedia.org"}
HOSTING_SUFFIXES = ("github.io", "vercel.app", "netlify.app", "mintlify.app", "pages.dev", "hf.space", "notion.site",
                    "gitbook.io", "readthedocs.io", "web.app", "framer.website", "streamlit.app")


def split_child(name: str) -> list[tuple[str, str, str]]:
    """Ways to read `name` as (parent name, relation, rule). Outermost suffix first."""
    s = name.strip()
    out = []
    m = re.match(r"^(.*\S)\s*\(([^()]+)\)$", s)
    if m and not (" " not in m.group(2) and abbreviates(m.group(2), m.group(1))):
        qual = m.group(2)
        rel = "port" if PORT_WORDS.search(qual) else "version" if re.search(r"(?i)(?:^|[\s\-_])v\d", qual) else "subset"
        out.append((m.group(1), rel, f"qualifier in parentheses ({qual})"))
    m = re.match(r"^(.*\S)\s+[-–—]\s+(\S.*)$", s) or re.match(r"^([^:]*[^:\s]):\s+(\S.*)$", s)
    if m:
        qual = m.group(2)
        out.append((m.group(1), "port" if PORT_WORDS.search(qual) else "subset", f"qualifier after a dash or colon ({qual})"))
    m = re.match(r"^(.*?[A-Za-z].*?)[\s_\-]*(?:v|ver\.?\s*|version\s*)?(\d+(?:\.\d+)*[a-z]?)$", s, re.I)
    if m and m.group(1).strip(" -_") and not re.search(r"\d$", m.group(1).strip(" -_")):
        base = m.group(1).strip(" -_")
        # "GSM8K", "WMT24": a number glued to a name is part of the name, not a version.
        glued = not re.search(r"[\s_\-]|v$", s[len(base):len(s) - len(m.group(2))], re.I) and not re.search(r"(?i)v$", base)
        num = m.group(2)
        if re.search(r"[A-Z]$", num):
            pass                        # "CorpusQA 1M": a size, not a version
        elif not glued and re.fullmatch(r"\d+", num) and 50 < int(num) < 1990:
            out.append((base, "subset", f"a size ({num})"))         # "MATH-500"
        elif not glued:
            out.append((base, "version", f"version number ({num})"))
        elif re.search(r"(?i)\bv$", base) or re.search(r"(?i)[\s_\-]v$", base):
            out.append((base[:-1].strip(" -_"), "version", f"version number (v{m.group(2)})"))
    words = re.split(r"([\s_\-]+)", s)
    if len(words) >= 3 and words[-1].lower() in SPLIT_WORDS | VERSION_WORDS | {"harbor"}:
        base = "".join(words[:-2]).strip(" -_")
        if base:
            last = words[-1].lower()
            rel = "port" if last == "harbor" else "version" if last in VERSION_WORDS else "subset"
            out.append((base, rel, f"split word ({words[-1]})"))
    return out


def _tokens(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text or "")
    text = re.sub(r"([A-Za-z])(\d)|(\d)([A-Za-z])", lambda m: " ".join(x for x in m.groups() if x), text)
    return [norm_name(t) for t in re.split(r"[^A-Za-z0-9]+", text) if norm_name(t)]


def abbreviates(short: str, full: str) -> bool:
    """Every word of `short` stands for words of `full`, in order: the same word, a prefix of it,
    or the initials of several ("swe atlas tw" ~ "SWE-Atlas Test Writing", "gdb" ~ "GraphicDesignBench").
    Words of `full` may be skipped; words of `short` may not."""
    s, f = _tokens(short), _tokens(full)
    if not s or not f:
        return False
    if norm_name(short) == norm_name(full):
        return True

    def go(i: int, j: int) -> bool:
        if i == len(s):
            return True
        for k in range(j, len(f)):
            t = s[i]
            if f[k].startswith(t) and go(i + 1, k + 1):
                return True
            if len(t) >= 2:
                for n in range(2, len(t) + 1):
                    if k + n <= len(f) and "".join(w[0] for w in f[k:k + n]) == t and go(i + 1, k + n):
                        return True
            # a word of `short` may also join two words of `full` ("swegym" = "swe gym", "tb4" = "t b 4")
            joined = ""
            for n in range(k, len(f)):
                joined += f[n]
                if n > k and joined == t and go(i + 1, n + 1):
                    return True
                if len(joined) >= len(t):
                    break
        return False

    return go(0, 0)


def registered_domain(host: str) -> str:
    host = host.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    for suffix in HOSTING_SUFFIXES:
        if host.endswith("." + suffix):
            return host
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "ac", "org", "edu") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def evidence(links: list[dict], hub_orgs: set[str], boards: set[str]) -> dict[str, set[str]]:
    """What a benchmark can share with another to show they belong together."""
    ev: dict[str, set[str]] = {"arxiv": set(), "owner": set(), "hf": set(), "hub": set(hub_orgs), "domain": set(),
                               "board": set(boards)}
    for link in links:
        url = link["url"]
        m = ARXIV_RE.search(url)
        if m:
            ev["arxiv"].add(m.group(1))
        if link.get("kind") == "leaderboard":
            continue
        m = re.match(r"https?://(?:www\.)?github\.com/([^/#?]+)/([^/#?]+)", url, re.I)
        if m:
            ev["owner"].add(m.group(1).lower())
        m = re.match(r"https?://huggingface\.co/datasets/([^/#?]+)/", url, re.I)
        if m:
            ev["hf"].add(m.group(1).lower())
        m = re.match(r"https?://hub\.harborframework\.com/datasets/([^/#?]+)/", url, re.I)
        if m:
            ev["hub"].add(m.group(1).lower())
        m = re.match(r"https?://([^/#?]+)", url)
        if m:
            dom = registered_domain(m.group(1))
            if dom not in SHARED_HOSTS:
                ev["domain"].add(dom)
    return ev


def shared_evidence(a: dict[str, set[str]], b: dict[str, set[str]], strong_only: bool = False) -> list[str]:
    kinds = ("arxiv", "owner", "hf", "hub", "domain") + (() if strong_only else ("board",))
    out = []
    for kind in kinds:
        common_ = sorted(a[kind] & b[kind])
        if common_:
            out.append(f"same {kind}: {common_[0]}")
    return out


def distinctive(name: str, key: str) -> bool:
    """A name no unrelated benchmark is likely to start with: five or more letters, or a
    four-letter acronym ("GPQA"), and not only ordinary words."""
    words = [w for w in re.split(r"[^a-z0-9]+", re.sub(r"(?i)bench", " bench ", name.lower())) if w]
    acronym = len(key) == 4 and bool(re.fullmatch(r"[A-Z0-9]{4}", re.sub(r"[^A-Za-z0-9]", "", name)))
    return (len(key) >= 5 or acronym) and not all(w in GENERIC for w in words)


# ---------------------------------------------------------------- inputs

def iter_record_files() -> list[tuple[Path, bool]]:
    files = [(p, True) for p in sorted(SNAPSHOTS.glob("*.json"))]
    files += [(p, False) for d in SOURCE_DIRS for p in sorted(d.glob("*/*.json"))]
    return files


def direct_boards(state):
    from bp.collect import boards
    from bp.priority import source_matcher

    pages = common.read_json(state / "boards.json", {})
    if pages:
        known = common.read_jsonl(state / "benchmarks.jsonl")
        match = source_matcher(known)
        by_id = common.by_id(known)
        for entry in boards.entries(pages):
            if entry["source"] == "Artificial Analysis":
                yield entry, by_id.get(match(entry))


def edition_leads(state):
    """Pass observed release labels through screening. A score is a lead, never proof of identity."""
    from bp import priority

    st = priority.load(state)
    known = {_new_rules(n) for b in st["benchmarks"] for n in (b["name"], *b.get("aliases", []))}
    mentions = priority.mentions(st)
    priority.external.apply_reviews(st, mentions)
    for bench in st["benchmarks"]:
        bid = bench["id"]
        root = st["by_id"][priority.top_of(bid, st["by_id"])]
        names = {common.norm(n) for n in [root["name"], *root.get("aliases", [])]}
        profile = st["profiles"].get(bid, {})
        edition = profile.get("edition") or {}
        rows = list(mentions.get(bid, {}).get("scores", []))
        rows.extend([profile.get("best_reported"), *profile.get("other_results", [])])
        prior = edition.get("compared_to")
        if prior:
            rows.append({**edition, "version": prior})
            for key, urls in profile.get("evidence", {}).items():
                if urls:
                    rows.append({"version": prior, "quote": profile["quotes"][key], "url": urls[0]})
        for row in rows:
            if not row or row.get("via") or not row.get("url"):
                continue
            label = priority.report_title(str(row.get("version") or row.get("label") or ""))
            if re.fullmatch(r"v?\d+(?:\.\d+)*", label, re.I):
                label = f"{root['name']} {label}"
            if _new_rules(label) in known or label == edition.get("name"):
                continue
            if not any(common.norm(base) in names and kind == "version" for base, kind, _ in split_child(label)):
                continue
            evidence = " ".join(str(row.get(k) or "") for k in ("label", "instrument", "quote", "context"))
            number = re.search(r"\d+(?:\.\d+)*$", label)
            if not number:
                continue
            suffix = re.escape(number[0]) + r"(?!\d|\.\d)"
            named = common.norm(label) in common.norm(evidence) and re.search(r"(?<![\d.])" + suffix, evidence)
            compared = row.get("version") == prior and re.search(r"\bv(?:ersion)?\s*" + suffix, evidence, re.I)
            if not (named or compared):
                continue
            known.add(_new_rules(label))
            yield {"name": label, "url": row["url"], "source": "Reported edition", "released": None,
                   "description": (row.get("context") or row.get("quote") or evidence)[:800]}
    # A newly resolved edition stops appearing in the parent's score queue.
    for bench in st["benchmarks"]:
        if "Reported edition" in bench.get("sources", []) and bench.get("links"):
            yield {"name": bench["name"], "url": bench["links"][0]["url"], "source": "Reported edition",
                   "released": None, "description": bench.get("summary") or ""}


def board_key(name):
    return norm_name(common.name_parts(name))


def board_id(name, previous=None):
    """An existing ID may have collapsed a decimal or a symbol in this title."""
    legacy = norm_name(name)
    key = board_key(name)
    if previous:
        if norm_name(previous) == legacy and board_key(previous) != key:
            return "lb-exact-" + key
        return "lb-" + legacy
    return "lb-" + key


def load_leaderboards(state=common.STATE) -> list[dict]:
    """Entries {name, source, url, description, released, links}. The new state file when present;
    descriptions and links come from the first version's file, which has them."""
    old = common.read_json(DATA / "leaderboards.json", []) or []
    old_by = {(board_key(e["name"]), e["source"]): e for e in old}
    new = common.read_json(state / "leaderboards.json", {})
    out = []
    for entry in new.get("benchmarks") or old:
        name, source = entry["name"], entry["source"]
        prev = old_by.get((board_key(name), source), {})
        out.append({"name": name, "source": source, "url": entry.get("url") or prev.get("url") or "",
                    "description": entry.get("description") or prev.get("description") or "",
                    "released": entry.get("released") or prev.get("released"),
                    "links": entry.get("links") or prev.get("links") or []})
    for entry, previous in direct_boards(state):
        if not previous or {board_id(entry["name"]), board_id(entry["name"], previous["name"])}.intersection(previous.get("rids", [])):
            out.append({"name": entry["name"], "source": entry["source"], "url": entry["url"],
                        "description": entry["context"], "released": None, "links": entry.get("links", [])})
    seen = {_new_rules(e["name"]) for e in out}
    out.extend(entry for entry in edition_leads(state) if _new_rules(entry["name"]) not in seen)
    return out


def load_model_cards(state=common.STATE) -> list[dict]:
    mc = common.read_json(state / "model_cards.json") or {}
    return mc.get("benchmarks") or []


def load_hub(state=common.STATE) -> list[dict]:
    """[{slug, description, links, tasks}] from data/state/harbor.json, else the first version's file."""
    new = common.read_json(state / "harbor.json")
    if new and new.get("hub"):
        out = []
        for h in new["hub"]:
            if isinstance(h, str):
                h = {"slug": h}
            out.append({"slug": h["slug"], "description": h.get("description") or h.get("title") or "",
                        "links": h.get("links") or [], "tasks": h.get("tasks")})
        return out
    old = common.read_json(DATA / "harbor_status.json", {}) or {}
    return [{"slug": slug, "description": info.get("description") or "", "links": info.get("links") or [],
             "tasks": info.get("tasks")} for slug, info in (old.get("hub_info") or {}).items()]


def load_adapter_rows(state=common.STATE) -> list[dict]:
    """The Adapter List: data/state/adapter.json, else the first version's export. A row that has
    left the sheet but is in the first version's export (with a link) is kept, marked `earlier`:
    it is still a benchmark, and its permanent id must keep resolving."""
    def row_of(r: dict, earlier: bool = False) -> dict:
        return {"name": r["name"], "link": r.get("link") or "", "description": r.get("description") or "",
                "domain": r.get("domain") or "", "mode": r.get("mode"), "earlier": earlier,
                "notes_links": r.get("notes_links") or []}
    new = common.read_json(state / "adapter.json")
    full = common.read_json(DATA / "adapter_list.json")
    old_rows = [r for r in (full or {}).get("rows") or [] if r.get("name")]
    if new and new.get("rows"):
        rows = [row_of(r) for r in new["rows"] if r.get("name")]
        have = {norm_title(r["name"]) for r in rows}
        # The first version's export is git-ignored; the committed list of names and links stands in for it.
        earlier = old_rows or (common.read_json(DATA / "established_benchmarks.json") or {}).get("benchmarks") or []
        rows += [row_of(r, True) for r in earlier if norm_title(r["name"]) not in have and r.get("link")]
        return rows
    if old_rows:
        return [row_of(r) for r in old_rows]
    est = common.read_json(DATA / "established_benchmarks.json") or {}
    return [{"name": b["name"], "link": b.get("link") or "", "description": "", "domain": "", "mode": None,
             "earlier": False} for b in est.get("benchmarks") or []]


# ---------------------------------------------------------------- step 1: candidates

def build_candidates(keys: Keys, known_rids: set[str], seen: Counter, state=common.STATE) -> list[dict]:
    """All candidates. Internal fields start with "_" and are not written."""
    groups = Groups()
    records: list[tuple[str, str, dict, bool]] = []
    for path, radar in iter_record_files():
        day = path.stem
        try:
            items = json.loads(path.read_text()).get("evidence_items", [])
        except (OSError, ValueError) as err:
            common.warn(f"skipped {path.name}: {err}")
            continue
        for rec in items:
            seen["records read"] += 1
            title = (rec.get("title") or "").strip()
            if not title:
                continue
            keep, traction = passes_rules(rec)
            if not keep:
                continue
            seen["passed rules"] += 1
            seen["admitted on traction"] += traction
            url = rec.get("url") or ""
            key = "u:" + norm_url(url) if url else "t:" + norm_title(title)
            axv = arxiv_id(rec)
            if axv:
                groups.union(key, "a:" + axv)
            if len(norm_title(title)) >= 20 and "/" not in title:
                groups.union(key, "t:" + norm_title(title))
            for extra in rec.get("artifact_urls") or []:
                if link_kind(extra) in ("code", "data", "paper"):
                    groups.union(key, "u:" + norm_url(extra))
            records.append((key, day, rec, radar))

    merged: dict[str, list[tuple[str, dict, bool]]] = {}
    for key, day, rec, radar in records:
        merged.setdefault(groups.find(key), []).append((day, rec, radar))

    candidates: list[dict] = []
    used: set[str] = set()
    for members in merged.values():
        members.sort(key=lambda m: (SOURCE_RANK.get(m[1].get("source"), 20), -len(m[1].get("summary") or "")))
        lead = members[0][1]
        axvs = [a for a in (arxiv_id(r) for _, r, _ in members) if a]
        ident = "arxiv-" + axvs[0].replace(".", "-") if axvs else \
            "r-" + hashlib.sha1(norm_url(lead.get("url") or lead["title"]).encode()).hexdigest()[:10]
        # When later records changed which record leads the group, its id changes too; keep the
        # id the screen or ids.json already knows, if any member's own id is one of them.
        alts = sorted({"arxiv-" + a.replace(".", "-") for a in axvs} | {record_hash(r) for _, r, _ in members})
        if ident not in known_rids or ident in used:
            alt = next((a for a in alts if a in known_rids and a not in used), None)
            if alt:
                seen["record ids kept from an earlier lead"] += 1
                ident = alt
        if ident in used:
            ident = next(a for a in alts + [ident + "-2"] if a not in used)
        used.add(ident)
        links: dict[str, str] = {}
        normed: set[str] = set()
        for _, rec, _ in members:
            for url in [rec.get("url")] + list(rec.get("artifact_urls") or []):
                if url and norm_url(url) not in normed:
                    normed.add(norm_url(url))
                    links[url] = link_kind(url)
        metrics: dict[str, float] = {}
        for _, rec, _ in members:
            for name, value in (rec.get("metrics") or {}).items():
                if isinstance(value, (int, float)):
                    metrics[name] = max(metrics.get(name, 0), value)
        dates = sorted(r.get("published_at") for _, r, _ in members if r.get("published_at"))
        summary = max((r.get("summary") or "" for _, r, _ in members[:3]), key=len)
        candidates.append({
            "rid": ident, "title": lead["title"].strip(), "summary": summary.strip()[:SUMMARY_CANDIDATE],
            "links": [{"url": u, "kind": k} for u, k in links.items()][:12],
            "published": dates[0][:10] if dates else None,
            "first_seen": min(day for day, _, _ in members),
            "sources": sorted({r.get("source") for _, r, _ in members if r.get("source")}),
            "authors": (lead.get("authors") or [])[:4],
            "orgs": sorted({o for _, r, _ in members for o in (r.get("organizations") or [])})[:6],
            "metrics": metrics,
            "origin": "radar" if any(radar for _, _, radar in members) else "own",
            "_alts": alts,
        })
    seen["merged candidates"] = len(candidates)

    # Benchmarks on aggregator leaderboards and named on model cards.
    boards: dict[str, list[dict]] = {}
    for entry in load_leaderboards(state):
        boards.setdefault(board_key(entry["name"]), []).append(entry)
    for b in load_model_cards(state):
        k = board_key(b["name"])
        if k and k not in boards:
            boards[k] = [{"name": b["name"], "source": "Model cards", "url": b.get("url") or "", "description": "",
                          "released": b.get("released"), "links": [b["url"]] if b.get("url") else [],
                          "_cards": True}]
    old_titles = {r["id"]: r.get("name") for r in common.read_jsonl(state / "screen.jsonl")
                  if r["id"].startswith("lb-")}
    for key, entries in boards.items():
        if not key:
            continue
        lead = max(entries, key=lambda e: len(e["description"]))
        # a link to a table that merely lists the benchmark is not the benchmark's own link
        links = [{"url": e["url"], "kind": "leaderboard"} for e in entries
                 if e["url"] and not e.get("_cards") and e.get("source") != "Benchmark Saturation"]
        links += [{"url": u, "kind": link_kind(u)} for e in entries for u in e.get("links") or []]
        legacy = "lb-" + norm_name(lead["name"])
        rid = board_id(lead["name"], old_titles.get(legacy))
        candidates.append({
            "rid": rid, "title": lead["name"], "summary": lead["description"][:SUMMARY_CANDIDATE],
            "links": _dedup_links(links),
            "published": min((e["released"] for e in entries if e.get("released")), default=None),
            "first_seen": None, "sources": sorted({e["source"] for e in entries}),
            "authors": [], "orgs": [], "metrics": {}, "origin": "leaderboard",
            "_boards": sorted({e["source"] for e in entries}),
        })
    seen["leaderboard candidates"] = len(boards)

    # Harbor Hub datasets that are not another version or subset of something already here.
    adapter_rows = load_adapter_rows(state)
    known = {family_key(c["title"], keys) for c in candidates}
    known |= {family_key(r["name"], keys) for r in adapter_rows}
    n_hub = 0
    for h in load_hub(state):
        slug = h["slug"]
        if "/" not in slug or HUB_NOT_EVAL.search(slug) or not h["description"]:
            continue
        name = slug.split("/", 1)[1].replace("-", " ").replace("_", " ")
        rid = "hub-" + norm_title(slug)
        # Once a candidate, always a candidate: the filter below only decides about new datasets.
        if rid not in known_rids and (family_key(name, keys) in known
                                      or family_key(h["description"].split(":")[0][:60], keys) in known):
            continue
        if rid in used:
            continue
        used.add(rid)
        n_hub += 1
        candidates.append({
            "rid": rid, "title": name,
            "summary": (h["description"] + f" Published on Harbor Hub as {slug}"
                        + (f", {h['tasks']} tasks" if h.get("tasks") else "") + ".")[:SUMMARY_CANDIDATE],
            "links": _dedup_links([{"url": f"https://hub.harborframework.com/datasets/{slug}", "kind": "data"}]
                                  + [{"url": u, "kind": link_kind(u)} for u in h.get("links") or []]),
            "published": None, "first_seen": None, "sources": ["Harbor Hub"],
            "authors": [], "orgs": [slug.split("/")[0]], "metrics": {}, "origin": "harbor",
            "_hub_org": slug.split("/")[0].lower(),
        })
    seen["harbor hub candidates"] = n_hub

    # Every row of the team's Adapter List.
    n_al = 0
    for row in adapter_rows:
        rid = "al-" + norm_title(row["name"])
        if rid in used:
            continue
        used.add(rid)
        n_al += 1
        summary = ". ".join(t.strip().rstrip(".") for t in (row["description"], "Domain: " + row["domain"] if row["domain"] else "") if t)
        summary += "." if summary else ""
        candidates.append({
            "rid": rid, "title": row["name"], "summary": summary[:SUMMARY_CANDIDATE],
            "links": [{"url": row["link"], "kind": link_kind(row["link"])}] if row["link"] else [],
            "published": None, "first_seen": None,
            "sources": ["Harbor Adapter List (earlier)" if row.get("earlier") else "Harbor Adapter List"],
            "authors": [], "orgs": [], "metrics": {}, "origin": "adapter_list",
            "_adapter": row,
            "_mode": row.get("mode") if row.get("mode") in common.MODES else None,
        })
    seen["adapter list candidates"] = n_al
    return candidates


def _dedup_links(links: list[dict]) -> list[dict]:
    out, seen = [], set()
    for link in links:
        if link.get("url") and norm_url(link["url"]) not in seen:
            seen.add(norm_url(link["url"]))
            out.append(link)
    return out


def public_candidate(c: dict) -> dict:
    return {k: v for k, v in c.items() if not k.startswith("_")}


# ---------------------------------------------------------------- screen seeding

def _upgrade(row: dict) -> dict | None:
    """The first version's `classify.upgrade`: a stored label as a current label, or None if it must be asked again."""
    version = row.get("prompt_version")
    if version == 2:
        return row
    if version != 1:
        return None
    if not row.get("bench"):
        return {k: row[k] for k in ("id", "model", "bench", "why", "prompt_version") if k in row}
    if not row.get("agentic"):
        return None
    out = {k: v for k, v in row.items() if k != "agentic"}
    out.update({"mode": "agentic", "cls": 10 if row.get("cls") == 9 else row.get("cls")})
    return out


def legacy_screen_rows(path: Path = LABELS) -> dict[str, dict]:
    done: dict[str, dict] = {}
    for row in common.read_jsonl(path):
        up = _upgrade(row)
        if up is None:
            continue
        bench = bool(up.get("bench"))
        done[up["id"]] = {
            "id": up["id"], "bench": bench, "why": str(up.get("why") or "")[:200],
            "name": up.get("name") if bench else None,
            "mode": up.get("mode") if bench else None,
            "area": up.get("cls") if bench else None,
            "sub": up.get("sub") if bench else None,
            "mm": bool(up.get("mm")) if bench else None,
            "judged_by": {"backend": "legacy", "model": up.get("model"), "prompt": f"legacy-{row.get('prompt_version')}"},
            # The first version stored no date; null rather than a made-up one.
            "judged_at": None,
        }
    return done


def seed_screen(labels: Path = LABELS, screen: Path = SCREEN) -> dict:
    legacy = legacy_screen_rows(labels)
    current = common.by_id(common.read_jsonl(screen))
    added = replaced = kept = 0
    for rid, row in legacy.items():
        old = current.get(rid)
        if old and (old.get("judged_by") or {}).get("backend") != "legacy":
            kept += 1
            continue
        if old is None:
            added += 1
        elif old != row:
            replaced += 1
        current[rid] = row
    common.write_jsonl(screen, list(current.values()))
    return {"legacy rows": len(legacy), "added": added, "updated": replaced, "kept newer rows": kept, "rows": len(current)}


# ---------------------------------------------------------------- step 2: benchmarks

def load_families(path: Path = FAMILIES) -> dict:
    fam = common.read_json(path, {}) or {}
    return {"parent": fam.get("parent") or [], "separate": fam.get("separate") or [], "name": fam.get("name") or {}}


class Resolver:
    def __init__(self, candidates: list[dict], screen: dict[str, dict], ids: dict, keys: Keys, families: dict,
                 found: dict[str, list[dict]] | None = None) -> None:
        self.trace: dict[str, list[str]] = defaultdict(list)   # rid -> notes
        self.count = Counter()
        self.cands = {c["rid"]: c for c in candidates}
        self.screen = dict(screen)
        # A candidate that now holds records screened earlier under other ids is a benchmark when any
        # of those screens said so (the first cut is loose).
        for c in candidates:
            own = screen.get(c["rid"])
            if own and own.get("bench"):
                continue
            alt = next((screen[a] for a in c.get("_alts") or [] if a != c["rid"] and (screen.get(a) or {}).get("bench")), None)
            if alt:
                self.screen[c["rid"]] = dict(alt, id=c["rid"])
                self.trace[c["rid"]].append(f"screen answer taken from earlier id {alt['id']}")
        self.ids = ids
        self.keys = keys
        self.families = families
        self.found = found or {}

    # ---- which candidates are benchmarks, and under which names

    def names_of(self, c: dict) -> list[tuple[str, int]]:
        """(spelling, rank) pairs: lower rank is preferred as the display name."""
        row = self.screen.get(c["rid"]) or {}
        gate = (row.get("name") or "").strip()
        origin = c["origin"]
        if origin in ("radar", "own"):
            return [(gate, 0)] if gate else []
        # A curated name is the record's identity. The screen's name counts only as a respelling of
        # it ("deepswe" -> "DeepSWE"); it often names the parent instead ("VideoMME w/o sub." -> "Video-MME").
        same = bool(gate) and self.keys.new(gate) == self.keys.new(c["title"])
        if origin == "leaderboard":
            return [(c["title"], 1)] + ([(gate, 4)] if same else [])
        if origin == "adapter_list":
            return [(c["title"], 3)] + ([(gate, 2)] if same else [])
        return ([(gate, 5)] if gate and abbreviates(c["title"], gate) else []) + [(c["title"], 6)]

    def group_keys(self, c: dict) -> list[str]:
        row = self.screen.get(c["rid"]) or {}
        origin = c["origin"]
        if origin in ("radar", "own"):
            key = self.keys.new(row.get("name") or "")
            return [key if len(key) >= 5 else "id:" + c["rid"]]
        if origin == "harbor":
            # A Hub slug is often abbreviated ("swe-atlas-tw"); the screen's name joins the record to
            # others only when the slug reads as an abbreviation of it, so "tasktrove-swegym-patched-v2"
            # does not become "SWE-Gym".
            ks = [self.keys.new(c["title"])]
            if row.get("name") and abbreviates(c["title"], row["name"]):
                ks.insert(0, self.keys.new(row["name"]))
            return [k for k in ks if len(k) >= 3] or ["id:" + c["rid"]]
        return [self.keys.new(c["title"]) or "id:" + c["rid"]]

    def admitted(self) -> list[dict]:
        out = []
        for c in self.cands.values():
            row = self.screen.get(c["rid"])
            if c["origin"] == "adapter_list":
                out.append(c)
                self.count["admitted from the Adapter List"] += 1
            elif row is None:
                self.count["not yet screened"] += 1
            elif row.get("bench"):
                out.append(c)
            if row is not None:
                self.count["screened"] += 1
        return out

    # ---- grouping

    def run(self) -> list[dict]:
        members = self.admitted()
        keys_of = {c["rid"]: self.group_keys(c) for c in members}
        self.split_collisions(members, keys_of)
        self.align_sources(members, keys_of)
        uf = Groups()
        for c in members:
            ks = keys_of[c["rid"]]
            for k in ks:
                uf.union("c:" + c["rid"], "k:" + k)
                self.trace[c["rid"]].append(f"key {k!r}")
        bucket: dict[str, list[dict]] = defaultdict(list)
        for c in members:
            bucket[uf.find("c:" + c["rid"])].append(c)
        groups = [self.make_group(ms) for ms in bucket.values()]
        for g in groups:
            # The key is the display name's, unless the group's records were given their own key
            # (a name two unrelated papers share).
            own = sorted({k for c in g["_members"] for k in keys_of[c["rid"]]})
            if g["key"] not in own and own:
                g["key"] = next((k for k in own if "_" in k), own[0])
        self.place(groups)
        self.assign_ids(groups)
        self.add_found(groups)
        return groups

    def align_sources(self, members, keys_of):
        """Use the previous pass's source discoveries before assigning permanent IDs."""
        by_record = self.ids.get("by_record", {})
        found = self.found_by_id()
        records = {}
        for c in members:
            rid = c["rid"]
            names = self.names_of(c)
            name = names[0][0] if names else c["title"]
            links = c["links"] + found.get(by_record.get(rid), [])
            records[rid] = dict(id=rid, name=name, **derived(links))
        for group in _same_sources(records.values()):
            keys = {keys_of[r["id"]][0] for r in group}
            if not any(k.startswith("id:") for k in keys):
                continue
            key = min(keys, key=lambda k: (k.startswith("id:"), k))
            for r in group:
                keys_of[r["id"]] = [key]

        papers = {ks[0]: records[rid] for rid, ks in keys_of.items() if rid.startswith("arxiv-")}
        for c in members:
            row = c.get("_adapter")
            if row and (paper := papers.get(keys_of[c["rid"]][0])):
                repo = _independent_repo(row, paper)
                if repo:
                    keys_of[c["rid"]] = keys_of.get(_hub_rid(row), ["id:" + c["rid"]])
                    c["links"] = _adapter_links(row, repo)

    def found_by_id(self):
        merged = self.ids.get("merged") or {}
        found: dict[str, list[dict]] = defaultdict(list)
        for bid, links in self.found.items():
            found[_final(bid, merged)] += links
        return found

    def add_found(self, groups: list[dict]) -> None:
        """Append discovered links after the benchmark's own, then refresh its source fields."""
        verified = common.read_json(common.DATA / "verified-sources.json", {})
        found = self.found_by_id()
        for g in groups:
            source = verified.get(g["id"])
            if source and source["name"] == g["name"]:
                links = [{"url": url, "kind": link_kind(url), "found": "verified"}
                         for url in source["urls"]]
                skip = set(source.get("obsolete", [])) | set(source["urls"])
                g["links"] = links + [l for l in g["links"] if l["url"] not in skip]
                g.update(derived(g["links"]))
            have = {norm_url(l["url"]) for l in g["links"]}
            extra = []
            for l in found.get(g["id"], []):
                if l.get("url") and norm_url(l["url"]) not in have:
                    have.add(norm_url(l["url"]))
                    extra.append({"url": l["url"], "kind": l.get("kind") or link_kind(l["url"]), "found": l.get("from")})
            if extra:
                g["links"] = g["links"] + extra
                g.update(derived(g["links"]))
                g["_found"] = extra
                self.count["benchmarks with found links"] += 1

    def split_collisions(self, members: list[dict], keys_of: dict[str, list[str]]) -> None:
        """Two papers that chose the same name ("AM-Bench") are not one benchmark. Records of the
        same name stay together unless they are different arXiv papers with no author, repository,
        dataset organisation or web domain in common; then each keeps its own key."""
        papers: dict[str, list[dict]] = defaultdict(list)
        for c in members:
            if c["origin"] in ("radar", "own"):
                papers[keys_of[c["rid"]][0]].append(c)
        for key, cs in papers.items():
            if len(cs) < 2 or key.startswith("id:"):
                continue
            uf = Groups()
            info = {c["rid"]: (c["rid"] if c["rid"].startswith("arxiv-") else None,
                               {norm_name(a) for a in c.get("authors") or [] if norm_name(a)},
                               evidence(c["links"], set(), set())) for c in cs}
            # Two repositories of the same name by different owners are two projects, unless the name
            # is an established benchmark (a paper, a leaderboard, the Adapter List), whose copies they are.
            established = any(c["rid"].startswith("arxiv-") for c in cs) or any(
                c["origin"] not in ("radar", "own") and key in keys_of[c["rid"]] for c in members)
            for i, a in enumerate(cs):
                for b in cs[i + 1:]:
                    xa, aa, ea = info[a["rid"]]
                    xb, ab, eb = info[b["rid"]]
                    if aa & ab or shared_evidence(ea, eb, strong_only=True):
                        uf.union(a["rid"], b["rid"])
                    elif xa and xb:
                        continue                                   # two papers
                    elif not xa and not xb and not established and (ea["owner"] | ea["hf"]) and (eb["owner"] | eb["hf"]):
                        continue                                   # two owners' repositories
                    else:
                        uf.union(a["rid"], b["rid"])
            clusters: dict[str, list[dict]] = defaultdict(list)
            for c in cs:
                clusters[uf.find(c["rid"])].append(c)
            if len(clusters) == 1:
                continue
            ordered = sorted(clusters.values(), key=lambda cl: (-len(cl), min((c["published"] or "9999") for c in cl)))
            for cl in ordered[1:]:
                papers_ = sorted(c["rid"] for c in cl if c["rid"].startswith("arxiv-"))
                if papers_:
                    new = key + "_" + papers_[0][len("arxiv-"):].replace("-", ".")
                else:
                    ev = info[min(c["rid"] for c in cl)][2]
                    new = key + "_" + norm_name(sorted(ev["owner"] | ev["hf"])[0] if ev["owner"] | ev["hf"] else min(c["rid"] for c in cl))
                for c in cl:
                    keys_of[c["rid"]] = [new]
                    self.trace[c["rid"]].append(f"same name as another paper or repository, nothing in common: own key {new!r}")
                self.count["same-name records kept apart"] += 1
            # A curated record of that name goes with the paper it shares a link with, if any.
            for c in members:
                if c["origin"] in ("radar", "own") or keys_of[c["rid"]][0] != key:
                    continue
                ev = evidence(c["links"], set(), set())
                for cl in ordered[1:]:
                    if any(shared_evidence(ev, info[m["rid"]][2], strong_only=True) for m in cl):
                        keys_of[c["rid"]] = list(keys_of[cl[0]["rid"]])
                        self.trace[c["rid"]].append("joins the paper it shares a link with")
                        break

    def lead_order(self, c: dict) -> tuple:
        return (ORIGIN_RANK[c["origin"]], 0 if (self.screen.get(c["rid"]) or {}).get("mode") else 1,
                -len(c.get("summary") or ""), c["rid"])

    def make_group(self, ms: list[dict]) -> dict:
        ms = sorted(ms, key=self.lead_order)
        spellings: list[tuple[str, int]] = []
        for c in ms:
            spellings += [(n, r) for n, r in self.names_of(c) if n]
        if not spellings:
            spellings = [(ms[0]["title"], 9)]
        freq = Counter(n for n, _ in spellings)
        override = None
        for n, _ in spellings:
            if self.keys.new(n) in self.families["name"]:
                override = self.families["name"][self.keys.new(n)]
        def score(item):
            n, r = item
            lower = n == n.lower() or n == n.upper() and len(n) > 6 and " " not in n and "-" in n
            sluggy = bool(re.fullmatch(r"[a-z0-9]+([-_][a-z0-9]+)+", n))
            acronym = bool(re.search(r"\S\s*\([^()\s]+\)$", n)) and \
                self.keys.new(n) == self.keys.new(re.sub(r"\s*\([^()]*\)$", "", n))
            return (0 if n in self.keys.keep else 1, 1 if (lower or sluggy) else 0, acronym, r, -freq[n], len(n), n)
        name = override or min(spellings, key=score)[0]
        aliases = sorted({n for n, _ in spellings if n != name}, key=str.lower)
        links = _dedup_links([l for c in ms for l in c["links"]])
        lead = ms[0]
        row = next((self.screen[c["rid"]] for c in ms if (self.screen.get(c["rid"]) or {}).get("bench")
                    and (self.screen.get(c["rid"]) or {}).get("mode")), None) or {}
        hub_orgs = {c["_hub_org"] for c in ms if c.get("_hub_org")}
        boards = {b for c in ms for b in c.get("_boards") or []}
        summary = next((c["summary"] for c in ms if c.get("summary")), "")
        published = min((c["published"] for c in ms if c.get("published")), default=None)
        first_seen = min((c["first_seen"] for c in ms if c.get("first_seen")), default=None)
        g = {
            "key": self.keys.new(name) or self.group_keys(lead)[0], "name": name, "aliases": aliases,
            "parent": None, "relation": None,
            "mode": row.get("mode") or next((c.get("_mode") for c in ms if c.get("_mode")), None),
            "area": row.get("area"), "sub": row.get("sub"),
            "screen_prompt": (row.get("judged_by") or {}).get("prompt"),
            "mm": any((self.screen.get(c["rid"]) or {}).get("mm") for c in ms),
            "links": links[:15],
            **derived(links),
            "published": published, "first_seen": first_seen,
            "sources": sorted({s for c in ms for s in c["sources"]}),
            "rids": sorted(c["rid"] for c in ms),
            "summary": _clip(summary, SUMMARY_BENCHMARK),
            "_members": ms,
            "_ev": evidence(links, hub_orgs, boards),
            "_names": sorted({self.keys.new(n) for n, _ in spellings if self.keys.new(n)}),
            "_spellings": [n for n, _ in sorted(spellings, key=score)],
            "_why": [],
        }
        return g

    # ---- parents

    def place(self, groups: list[dict]) -> None:
        by_key: dict[str, list[dict]] = defaultdict(list)
        for g in groups:
            for k in g["_names"]:
                by_key[k].append(g)
        separate = {(self.keys.new(s["name"]), self.keys.new(s["from"])) for s in self.families["separate"]}
        forced = {self.keys.new(p["child"]): p for p in self.families["parent"]}
        link: dict[int, tuple[dict, str, str]] = {}
        for g in groups:
            hand = next((forced[k] for k in g["_names"] if k in forced), None)
            if hand:
                parents = [p for p in by_key.get(self.keys.new(hand["parent"]), []) if p is not g]
                if parents:
                    link[id(g)] = (parents[0], hand["relation"], f"data/families.json: {hand.get('why', '')}")
                    continue
            for spelling in g["_spellings"]:
                found = self.find_parent(g, spelling, by_key, separate)
                if found:
                    link[id(g)] = found
                    break
        # Point every child at a top-level benchmark; drop links that would form a loop.
        for g in groups:
            if id(g) not in link:
                continue
            parent, relation, why = link[id(g)]
            path = [g]
            while id(parent) in link and parent not in path:
                path.append(parent)
                parent = link[id(parent)][0]
            if parent in path:
                g["_why"].append("parent rule dropped: it would make a loop")
                continue
            g["_parent"], g["relation"] = parent, relation
            g["_why"].append(f"{relation} of {parent['name']!r}: {why}")
            self.count[f"children: {relation}"] += 1

    @staticmethod
    def paper_authors(g: dict) -> set[str]:
        return {norm_name(a) for c in g["_members"] if c["rid"].startswith("arxiv-") for a in c.get("authors") or [] if norm_name(a)}

    def find_parent(self, g: dict, spelling: str, by_key: dict, separate: set) -> tuple[dict, str, str] | None:
        for base, relation, rule in split_child(spelling):
            for attempt in range(4):        # "SWE-bench Verified (Agentless)": try the nearest name first
                pkey = self.keys.new(base)
                if not pkey or pkey in g["_names"]:
                    break
                cands = [p for p in by_key.get(pkey, []) if p is not g]
                if cands:
                    p = cands[0]
                    if any((n, pk) in separate for n in g["_names"] for pk in p["_names"]):
                        g["_why"].append(f"kept apart from {p['name']!r} by data/families.json")
                        return None
                    shared = shared_evidence(g["_ev"], p["_ev"], strong_only=True)
                    if shared:
                        return p, relation, f"{spelling!r} is {base!r} + {rule}; {shared[0]}"
                    # Weaker grounds (a shared leaderboard, a distinctive name) do not hold against two
                    # papers by different authors: "K-Bench 01" is not a version of another team's "K-Bench".
                    ga, pa = self.paper_authors(g), self.paper_authors(p)
                    if ga and pa and not ga & pa:
                        g["_why"].append(f"{spelling!r} looks like {base!r} + {rule}, but the papers have no author in common")
                        return None
                    shared = shared_evidence(g["_ev"], p["_ev"])
                    if shared:
                        return p, relation, f"{spelling!r} is {base!r} + {rule}; {shared[0]}"
                    if distinctive(base, pkey):
                        return p, relation, f"{spelling!r} is {base!r} + {rule}; the parent's name is distinctive"
                    g["_why"].append(f"{spelling!r} looks like {base!r} + {rule}, but the name is generic and nothing else is shared")
                    return None
                nxt = split_child(base)
                if not nxt:
                    break
                base = nxt[0][0]
        return None

    # ---- ids

    def assign_ids(self, groups: list[dict]) -> None:
        db = self.ids
        db.setdefault("by_key", {}); db.setdefault("by_record", {}); db.setdefault("merged", {}); db.setdefault("next", 1)

        def resolve(pid: str) -> str:
            seen = set()
            while pid in db["merged"] and pid not in seen:
                seen.add(pid)
                pid = db["merged"][pid]
            return pid

        def origin_of(rid: str) -> int:
            return {"al": 1, "lb": 2, "hub": 3}.get(rid.split("-", 1)[0], 0)

        # Each group's claims on old ids: (strength, pid). Lower strength is stronger.
        claims: dict[str, list[tuple[tuple, int]]] = defaultdict(list)
        for i, g in enumerate(groups):
            mine: dict[str, tuple] = {}
            for c in g["_members"]:
                for r in [c["rid"]] + [a for a in c.get("_alts") or [] if a != c["rid"]]:
                    if r in db["by_record"]:
                        pid = resolve(db["by_record"][r])
                        s = (0, origin_of(r) if r == c["rid"] else 5)
                        mine[pid] = min(mine.get(pid, (9, 9)), s)
            for n in g["_spellings"]:
                k = self.keys.old(n)
                if k in db["by_key"]:
                    pid = resolve(db["by_key"][k])
                    mine[pid] = min(mine.get(pid, (9, 9)), (1, 8))
            g["_claims"] = mine
            for pid, s in mine.items():
                claims[pid].append((s, g["first_seen"] or g["published"] or "9999", -len(g["rids"]), g["name"].lower(), i))
        winner = {pid: min(cs)[-1] for pid, cs in claims.items()}
        for pid, cs in claims.items():
            losers = [groups[c[-1]] for c in cs if c[-1] != winner[pid] and c[0][0] == 0]
            for lg in losers:
                lg["_why"].append(f"old id {pid} stays with {groups[winner[pid]]['name']!r} (it holds the old lead record)")
                self.count["old ids split off"] += 1

        order = sorted(range(len(groups)), key=lambda i: (groups[i]["first_seen"] or groups[i]["published"] or "9999",
                                                         groups[i]["name"].lower()))
        for i in order:
            g = groups[i]
            # Only ids won through a record may be merged: a name key alone is not enough evidence to
            # retire an id for good (its record may just be missing today).
            num = lambda p: int(p.split("-")[1])
            by_record = sorted((p for p, w in winner.items() if w == i and g["_claims"][p][0] == 0), key=num)
            by_name = sorted((p for p, w in winner.items() if w == i and g["_claims"][p][0] != 0), key=num)
            won = by_record or by_name[:1]
            if won:
                pid = won[0]
                for other in won[1:]:
                    db["merged"][other] = pid
                    self.count["ids merged"] += 1
                    g["_why"].append(f"old id {other} merged into {pid}")
            else:
                pid = f"bp-{db['next']:06d}"
                db["next"] += 1
                self.count["ids newly assigned"] += 1
                g["_why"].append(f"new id {pid}")
            g["id"] = pid
        for g in groups:
            db["by_key"][g["key"]] = g["id"]
            for c in g["_members"]:
                db["by_record"][c["rid"]] = g["id"]
        for g in groups:
            if g.get("_parent"):
                g["parent"] = g["_parent"]["id"]

    @staticmethod
    def public(g: dict) -> dict:
        keys = ("id", "key", "name", "aliases", "parent", "relation", "mode", "area", "sub", "mm", "links", "arxiv",
                "repo", "hf_dataset", "published", "first_seen", "sources", "rids", "summary")
        out = {k: g.get(k) for k in keys}
        if g.get("proposed_parent"):
            out["proposed_parent"] = g["proposed_parent"]
        if g.get("screen_prompt") not in (None, "legacy-1", "legacy-2", "screen-1"):
            out["screen_prompt"] = g["screen_prompt"]
        return out


def derived(links: list[dict]) -> dict:
    """arxiv, repo and hf_dataset: the first link of each kind, in the order given."""
    return {
        "arxiv": _first(links, r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})|huggingface\.co/papers/(\d{4}\.\d{4,5})"),
        "repo": _first([l for l in links if l.get("kind") != "leaderboard"],
                       r"github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?)(?:\.git)?(?:[/#?]|$)"),
        "hf_dataset": _first(links, r"huggingface\.co/datasets/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+?)(?:[/#?]|$)"),
    }


def _same_sources(records):
    """A shared paper only resolves an exact name when the artifacts agree."""
    groups = defaultdict(list)
    for b in records:
        if b.get("arxiv") and not b.get("parent"):
            groups[norm_name(b["name"]), b["arxiv"]].append(b)
    for (name, _), rows in groups.items():
        if name and len(rows) > 1 and all(
            len({b[k].lower() for b in rows if b.get(k)}) <= 1 for k in ("repo", "hf_dataset")
        ):
            yield rows


def _independent_repo(row, paper):
    """A Hub entry and a same-named paper can point to different projects."""
    if not (row.get("link") or "").startswith("https://hub.harborframework.com/datasets/"):
        return None
    if not paper.get("arxiv") or not paper.get("repo") or norm_name(row["name"]) != norm_name(paper["name"]):
        return None
    notes = row.get("notes_links") or []
    repos = {m[1].lower() for url in notes if (m := re.match(r"https://github\.com/([^/]+/[^/#?]+)", url))}
    if len(repos) != 1 or any(paper["arxiv"] in url for url in notes):
        return None
    repo, = repos
    owner, slug = repo.split("/")
    old_owner, old_slug = paper["repo"].lower().split("/")
    if owner != old_owner and norm_name(slug) == norm_name(row["name"]) and norm_name(old_slug) != norm_name(slug):
        return repo
    return None


def _adapter_links(row, repo):
    return [{"url": row["link"], "kind": "web"}, {"url": "https://github.com/" + repo, "kind": "code"}]


def _hub_rid(row):
    return "hub-" + norm_title(row["link"].split("/datasets/")[1])


def reconcile(benchmarks: list[dict], adapter_rows: list[dict], ids: dict) -> tuple[list[dict], dict[str, str]]:
    """Reconcile an existing catalogue without the raw discovery feeds. Update its ID registry in place."""
    rows = {b["id"]: dict(b) for b in benchmarks}
    adapters = {"al-" + norm_title(a["name"]): a for a in adapter_rows}
    for b in benchmarks:
        if b.get("parent") or not any(r.startswith("arxiv-") for r in b.get("rids", [])):
            continue
        for rid in b["rids"]:
            row = adapters.get(rid)
            if not row or not (repo := _independent_repo(row, b)):
                continue
            paper = rows[b["id"]]
            paper["links"] = [l for l in paper["links"] if l["url"] != row["link"]]
            paper["rids"] = [r for r in paper["rids"] if r != rid]
            paper["sources"] = [s for s in paper["sources"] if not s.startswith("Harbor Adapter List")]
            paper["aliases"] = [a for a in paper["aliases"] if a != row["name"]]
            hub = rows.get(ids["by_record"].get(_hub_rid(row)))
            if hub and hub is not paper:
                hub["links"] = _dedup_links(hub["links"] + _adapter_links(row, repo))
                hub["repo"] = hub.get("repo") or repo
                hub["rids"] = sorted(hub["rids"] + [rid])
                hub["sources"] = sorted(set(hub["sources"]) | {"Harbor Adapter List"})
                hub["aliases"] = sorted((set(hub["aliases"]) | {hub["name"]}) - {row["name"]})
                hub["name"] = row["name"]
                ids["by_record"][rid] = hub["id"]
                continue
            bid = f"bp-{ids['next']:06d}"
            ids["next"] += 1
            ids["by_key"]["id:" + rid] = ids["by_record"][rid] = bid
            rows[bid] = dict(id=bid, key="id:" + rid, name=row["name"], aliases=[], parent=None, relation=None,
                             mode=row.get("mode"), area=None, sub=None, mm=False, links=_adapter_links(row, repo),
                             arxiv=None, repo=repo, hf_dataset=None, published=None, first_seen=None,
                             sources=["Harbor Adapter List"], rids=[rid], summary=row.get("description") or "")

    redirects = {}
    for group in _same_sources(rows.values()):
        group.sort(key=lambda b: b["id"])
        keep = group[0]
        keep["links"] = _dedup_links([l for b in group for l in b["links"]])
        for field in ("repo", "hf_dataset"):
            keep[field] = next((b[field] for b in group if b.get(field)), None)
        for field in ("sources", "rids"):
            keep[field] = sorted({v for b in group for v in b[field]})
        keep["aliases"] = sorted({v for b in group for v in [b["name"], *b["aliases"]]} - {keep["name"]})
        for old in group[1:]:
            redirects[old["id"]] = keep["id"]
            del rows[old["id"]]
    for b in rows.values():
        if b.get("parent") in redirects:
            b["parent"] = redirects[b["parent"]]
    ids["merged"].update(redirects)
    for table in ("by_key", "by_record"):
        for key, bid in ids[table].items():
            if bid in redirects:
                ids[table][key] = redirects[bid]
    return list(rows.values()), redirects


def load_found(path: Path = FOUND) -> dict[str, list[dict]]:
    """{benchmark id: links} from data/state/found_links.jsonl, when it is there."""
    found = {r["id"]: r["links"] for r in common.read_jsonl(path) if r.get("links")}
    for entry, previous in direct_boards(path.parent):
        if previous and entry.get("links"):
            found.setdefault(previous["id"], []).extend(
                {"url": url, "kind": link_kind(url), "from": entry["source"]} for url in entry["links"])
    return found


def _first(links: list[dict], pattern: str) -> str | None:
    for link in links:
        m = re.search(pattern, link["url"], re.I)
        if m:
            return next(x for x in m.groups() if x)
    return None


def _clip(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= n:
        return text
    cut = text[:n - 1]
    return (cut[:cut.rfind(" ")] if " " in cut[n // 2:] else cut).rstrip(" ,;:") + "…"


# ---------------------------------------------------------------- orchestration

def candidate_file(state):
    return (common.WORK if state.resolve() == common.STATE else state.parent) / "candidates.jsonl"


def compute(ids: dict | None = None, state=common.STATE) -> tuple[list[dict], list[dict], Resolver, Counter]:
    keys = Keys(load_aliases())
    screen = common.by_id(common.read_jsonl(state / "screen.jsonl"))
    ids = ids if ids is not None else (common.read_json(state.parent / "ids.json") or {"next": 1, "by_key": {}, "by_record": {}, "merged": {}})
    seen = Counter()
    candidates = build_candidates(keys, set(screen) | set(ids.get("by_record", {})), seen, state)
    res = Resolver(candidates, screen, ids, keys, load_families(), load_found(state / "found_links.jsonl"))
    groups = res.run()
    common.apply_relationships(groups, common.by_id(common.read_jsonl(state / "profiles.jsonl")))
    return candidates, groups, res, seen


def explain(name: str, state=common.STATE) -> int:
    candidates, groups, res, _ = compute(state=state)
    key = res.keys.new(name)
    hits = [g for g in groups if key in g["_names"] or key == g["key"]]
    if not hits:
        hits = [g for g in groups if key and any(key in n for n in g["_names"])][:10]
        common.say(f"no benchmark has the key {key!r}; {len(hits)} contain it:" if hits else f"no benchmark matches key {key!r}")
    loose = [c for c in candidates if key in {k for k in res.group_keys(c)} and c["rid"] not in {r for g in hits for r in g["rids"]}]
    for g in hits:
        common.say(f"\n{g['id']}  {g['name']}  key={g['key']}")
        common.say(f"  spellings: {g['_spellings']}")
        if g.get("_parent"):
            common.say(f"  parent: {g['_parent']['id']} {g['_parent']['name']} ({g['relation']})")
        kids = [k for k in groups if k.get("_parent") is g]
        for k in kids:
            common.say(f"  child: {k['id']} {k['name']} ({k['relation']})")
        for w in g["_why"]:
            common.say(f"  rule: {w}")
        common.say(f"  evidence: { {k: sorted(v)[:4] for k, v in g['_ev'].items() if v} }")
        for l in g.get("_found") or []:
            common.say(f"  found link ({l.get('found')}, data/state/found_links.jsonl): {l['kind']} {l['url']}")
        common.say(f"  arxiv={g.get('arxiv')} repo={g.get('repo')} hf_dataset={g.get('hf_dataset')}")
        common.say(f"  old ids claimed: {g.get('_claims')}")
        for c in g["_members"]:
            row = res.screen.get(c["rid"]) or {}
            common.say(f"  record {c['rid']} [{c['origin']}] {c['title'][:80]!r} screen={row.get('bench')} "
                       f"name={row.get('name')!r} {res.trace[c['rid']]}")
    for c in loose:
        row = res.screen.get(c["rid"])
        common.say(f"\nnot a benchmark: {c['rid']} [{c['origin']}] {c['title'][:80]!r} "
                   f"{'not yet screened' if row is None else 'screen said: ' + str(row.get('why'))}")
    return 0 if hits else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m bp.resolve", description=__doc__.split("\n")[0])
    ap.add_argument("--state-dir", type=Path, default=common.STATE)
    ap.add_argument("--seed-screen", action="store_true", help="convert data/labels.jsonl into data/state/screen.jsonl")
    ap.add_argument("--explain", metavar="NAME", help="show how a name was resolved; writes nothing")
    ap.add_argument("--dry-run", action="store_true", help="compute and print counters; write nothing")
    args = ap.parse_args(argv)

    state = args.state_dir.resolve()
    screen = state / "screen.jsonl"
    id_file = state.parent / "ids.json"
    if args.seed_screen:
        counts = seed_screen(screen=screen)
        common.say(f"screen seeded from {LABELS.name}: {counts}")
        common.say("RESULT " + json.dumps({"attempted": counts["legacy rows"], "ok": counts["legacy rows"], "failed": 0, **counts}))
        return 0
    if args.explain:
        return explain(args.explain, state)

    if not screen.exists():
        common.warn(f"{screen} is missing: run `python3 -m bp.resolve --seed-screen` first")
    ids = common.read_json(id_file) or {"next": 1, "by_key": {}, "by_record": {}, "merged": {}}
    before = {p for p in list(ids.get("by_key", {}).values()) + list(ids.get("by_record", {}).values())}
    candidates, groups, res, seen = compute(ids, state)
    if not candidates:
        common.warn("no candidates: nothing to do")
        return 1

    current = {g["id"] for g in groups}
    lost = sorted(p for p in before if _final(p, ids["merged"]) not in current)
    top = [g for g in groups if not g["parent"]]
    counters = {
        "attempted": seen["records read"], "ok": len(groups), "failed": 0,
        "records read": seen["records read"], "passed rules": seen["passed rules"],
        "admitted on traction": seen["admitted on traction"],
        "record ids kept from an earlier lead": seen["record ids kept from an earlier lead"],
        "candidates": len(candidates),
        "candidates by origin": dict(Counter(c["origin"] for c in candidates)),
        "screened": res.count["screened"], "not yet screened": res.count["not yet screened"],
        "benchmarks": len(groups), "top level": len(top),
        "parents": len({g["parent"] for g in groups if g["parent"]}),
        "children": {r: res.count[f"children: {r}"] for r in ("version", "subset", "port")},
        "ids newly assigned": res.count["ids newly assigned"], "ids merged": res.count["ids merged"],
        "old ids split off": res.count["old ids split off"], "old ids not resolving": len(lost),
        "with found links": res.count["benchmarks with found links"],
    }
    common.say(f"records {seen['records read']} -> passed rules {seen['passed rules']} -> candidates {len(candidates)} "
               f"({counters['candidates by origin']})")
    common.say(f"screened {counters['screened']}, not yet screened {counters['not yet screened']}")
    common.say(f"benchmarks {len(groups)}: {len(top)} top level, {counters['parents']} parents, children {counters['children']}")
    common.say(f"ids: {counters['ids newly assigned']} new, {counters['ids merged']} merged, "
               f"{counters['old ids split off']} split off, {len(lost)} old ids not resolving {lost[:10]}")
    if not args.dry_run:
        common.write_jsonl(candidate_file(state), [public_candidate(c) for c in candidates], key="rid")
        common.write_jsonl(state / "benchmarks.jsonl", [Resolver.public(g) for g in groups])
        common.write_json(id_file, _sorted_ids(ids), indent=0)
    common.say("RESULT " + json.dumps(counters))
    return 0


def _final(pid: str, merged: dict) -> str:
    seen = set()
    while pid in merged and pid not in seen:
        seen.add(pid)
        pid = merged[pid]
    return pid


def _sorted_ids(ids: dict) -> dict:
    return {k: (dict(sorted(v.items())) if isinstance(v, dict) else v) for k, v in sorted(ids.items())}


if __name__ == "__main__":
    sys.exit(main())
