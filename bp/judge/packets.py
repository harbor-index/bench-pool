"""What the judge reads about one benchmark: paper, README and file list, dataset card, project page.

Everything fetched is cached under `data/raw/pages2/`, one JSON file per URL:
- a paper that was read in full is never fetched again;
- an abstract-only paper is tried again after 7 days (the full text may have appeared);
- READMEs and project pages refresh on repository updates or a schedule. If a fetch
  fails, the older copy is used, so a network blip does not change what is read;
- a failed fetch is remembered for 3 days and then tried again. It is never stored as "empty".

`build(bench, cache)` returns a packet: `{"id", "name", "text", "input", "read", "readable", "notes"}`.
`input` is a digest of `text` alone (no dates), so it changes only when what there is to read changes.
With `Cache(offline=True)` nothing is fetched: the packet is built from whatever is cached, whatever its age.

Review requires a paper, abstract, README, dataset card or project page and at least
400 characters of fetched text or a catalogue description of at least 300 characters.
"""
from __future__ import annotations

import gzip
import datetime as dt
import hashlib
import html as html_lib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from bp import common

CACHE = common.RAW / "pages2"
TOTAL_LIMIT = 120_000        # characters of text handed to the judge for one benchmark
README_LIMIT = 20_000
CARD_LIMIT = 12_000
PAGE_LIMIT = 20_000
PAGE_MIN = 600               # less text than this is a script-rendered shell, not something to read
OTHERS_RESERVED = 30_000     # when the paper is long, this much is still kept for README, card and pages
FETCHED_MIN = 400
SUMMARY_MIN = 300
README_DAYS = 14
ABSTRACT_DAYS = 7
FAILED_DAYS = 3
AGGREGATORS = ("llm-stats.com", "artificialanalysis.ai", "zeroeval.com", "evaleval/benchmark-saturation",
               "epoch.ai/benchmarks", "paperswithcode.com", "scale.com/leaderboard")
BROWSER_UA = "Mozilla/5.0 (compatible; bench-pool/2; reads each page once)"


# ------------------------------------------------------------------ cache

class Cache:
    def __init__(self, root: Path = CACHE, offline: bool = False):
        self.root, self.offline = Path(root), offline

    def path(self, url: str) -> Path:
        return self.root / (hashlib.sha1(url.encode()).hexdigest()[:24] + ".json")

    def get(self, url: str) -> dict | None:
        try:
            return common.read_json(self.path(url))
        except ValueError:
            return None

    def put(self, url: str, entry: dict) -> dict:
        entry = {"url": url, "fetched": common.today().isoformat(), "fetched_at": common.now(), **entry}
        common.write_json(self.path(url), entry, indent=None)
        return entry

    @staticmethod
    def age(entry: dict, field: str = "fetched") -> float:
        try:
            return (common.today() - dt.date.fromisoformat(entry.get(field, ""))).days
        except ValueError:
            return 1e9

    def retry_later(self, entry: dict | None) -> bool:
        if not entry:
            return False
        if not entry.get("ok"):
            return self.age(entry) < FAILED_DAYS
        return "failed_on" in entry and self.age(entry, "failed_on") < FAILED_DAYS

    def load(self, url: str, fetcher, max_age: float | None, notes: list[str]) -> dict | None:
        """The cached entry for `url`, fetched with `fetcher()` when missing or too old. None if it cannot be had."""
        entry = self.get(url)
        good = bool(entry and entry.get("ok"))
        if good and (self.offline or max_age is None or self.age(entry) < max_age):
            return entry
        if self.offline:
            return entry if good else None
        if self.retry_later(entry):
            if good:
                return entry
            notes.append(f"{url}: not fetched again yet, failed on {entry.get('fetched')}: {entry.get('error')}")
            return None
        try:
            got = fetcher()
        except common.FetchError as err:
            note = f"{err.status or 'no answer'} {err.note}".strip()[:120]
            if good:
                notes.append(f"{url}: refetch failed ({note}), used the copy from {entry.get('fetched')}")
                # Keep the successful content and its original fetch time.
                common.write_json(self.path(url), dict(entry, failed_on=common.today().isoformat()), indent=None)
                return entry
            notes.append(f"{url}: fetch failed ({note})")
            self.put(url, {"ok": False, "error": note})
            return None
        return self.put(url, {"ok": True, **got})

    def fresh(self, url: str, max_age: float | None) -> bool:
        """Is there nothing to do for `url` right now (a good copy young enough, or a recent failure)?"""
        entry = self.get(url)
        if not entry:
            return False
        return self.retry_later(entry) or (entry.get("ok") and (max_age is None or self.age(entry) < max_age))


# ------------------------------------------------------------------ text helpers

def mark_selections(page: str) -> str:
    """Keep explicit tab and toggle state beside the label when tags are stripped."""
    return re.sub(r"""(?i)<[a-z][^<>]*\saria-(?:pressed|selected)\s*=\s*["']?(true|false)\b[^<>]*>""",
                  lambda m: m[0] + (" [selected] " if m[1].lower() == "true" else " [not selected] "), page)


def html_to_text(page: str) -> str:
    page = re.sub(r'(?is)<math[^>]*?alttext="([^"]*)"[^>]*>.*?</math>', r" \1 ", page)   # keep numbers set as formulas
    page = re.sub(r"(?is)<(script|style|nav|header|footer|math|svg|noscript)[^>]*>.*?</\1>", " ", page)
    page = re.sub(r"(?i)</(p|div|h\d|li|tr|section|figcaption|table)>|<br[^>]*>", "\n", page)
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", mark_selections(page)))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def drop_references(text: str) -> str:
    """Cut the bibliography but keep appendices that follow it."""
    m = None
    for m in re.finditer(r"\n\s*(References|Bibliography|REFERENCES)\s*\n", text):
        pass
    if not m or m.start() < len(text) * 0.3:
        return text
    tail = text[m.end():]
    app = re.search(r"(?m)^[ \t]*(?:Appendix|Appendices|APPENDIX|Supplementary|"
                    r"[A-Z]\.?\s+(?:[A-Z][a-z]+ )?(?:Details|Methods|Protocol|Results|Statement|Prompts?|Examples?))\b", tail)
    # A generic appendix A may precede the first recognized title.
    for cand in re.finditer(r"(?m)^[ \t]*A\.? +[A-Z][a-z]+(?: [A-Za-z&-]+){1,9}[ \t]*$", tail):
        if app and app.start() <= cand.start():
            break
        if re.search(r"\n\s*B\.?\s+[A-Z][a-z]+(?: [A-Za-z&-]+){0,9}\s*\n", tail[cand.end():]):
            app = cand
            break
    return text[:m.start()] + ("\n[reference list removed]\n" + tail[app.start():] if app else "\n[reference list removed]")


_EVIDENCE = re.compile(
    r"(?im)^[ \t#]*(?:table\s+[A-Z]?\d+|[^\n]{0,50}\b(?:methods?|methodology|evaluation|protocol|"
    r"experimental setup|metrics?|scoring|results?|appendix|supplementary)\b[^\n]{0,65}$)"
)


def paper_excerpt(text: str, limit: int) -> str:
    """Keep the introduction and evidence in document order, marking each gap."""
    if len(text) <= limit:
        return text
    blocks = re.findall(r".{1,4000}(?:\n|\Z)|.{4000}", text, re.S)
    anchors = {i for i, block in enumerate(blocks) if _EVIDENCE.search(block)}
    nearby = {j for i in anchors for j in (i - 1, i + 1)}

    def rank(i):
        if i < 2 or i == len(blocks) - 1:
            return 0
        return 1 if i in anchors else 2 if i in nearby else 3

    gap = "\n[passage omitted]\n"
    selected = set()
    for i in sorted(range(len(blocks)), key=rank):
        cost = len(blocks[i]) + len(gap)
        if cost <= limit:
            selected.add(i)
            limit -= cost
    return "".join(("" if i == 0 or i - 1 in selected else gap) + blocks[i] for i in sorted(selected))


def clean_readme(text: str, limit: int = README_LIMIT) -> str:
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)          # dataset-card front matter
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<img[^>]*>|<a [^>]*>|</a>|</?(p|div|h\d|br|picture|source|table|tr|td|th|details|summary)[^>]*>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()[:limit]


def pdf_to_text(body: bytes) -> str:
    """Through the `pdftotext` command when it is installed; "" otherwise."""
    if not shutil.which("pdftotext"):
        return ""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as fh:
        fh.write(body)
        fh.flush()
        try:
            proc = subprocess.run(["pdftotext", "-q", fh.name, "-"], capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return ""
    text = proc.stdout.decode("utf-8", "replace")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)                      # words split at a line end
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\x0c]+", " ", text)).strip()


# ------------------------------------------------------------------ where things are

def arxiv_of(bench: dict) -> str | None:
    if bench.get("arxiv"):
        return str(bench["arxiv"])
    for link in bench.get("links") or []:
        m = re.search(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})|10\.48550/arxiv\.(\d{4}\.\d{4,5})", link.get("url", ""), re.I)
        if m:
            return m.group(1) or m.group(2)
    return None


def repo_of(bench: dict) -> str | None:
    if bench.get("repo"):
        return str(bench["repo"])
    for link in bench.get("links") or []:
        url = link.get("url", "")
        if link.get("kind") == "leaderboard" or any(a in url for a in AGGREGATORS):
            continue
        m = re.match(r"https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?(?:[#?].*)?$", url)
        if m and m.group(1) not in ("orgs", "topics", "sponsors"):
            return f"{m.group(1)}/{m.group(2)}"
    return None


def hf_of(bench: dict) -> str | None:
    if bench.get("hf_dataset"):
        return str(bench["hf_dataset"])
    for link in bench.get("links") or []:
        m = re.search(r"huggingface\.co/datasets/([\w.-]+/[\w.-]+)", link.get("url", ""))
        if m:
            return m.group(1)
    return None


def page_links(bench: dict, *, project_only=False) -> list[str]:
    """First-party project pages, scoreboards and non-arXiv papers."""
    out = []
    for link in bench.get("links") or []:
        url = link.get("url", "")
        if project_only and (link.get("kind") not in ("web", "leaderboard") or "raw.githubusercontent.com/" in url):
            continue
        if not url.startswith(("http://", "https://")):
            continue
        if any(a in url for a in AGGREGATORS) or re.search(r"arxiv\.org|10\.48550/arxiv|github\.com/|huggingface\.co/", url, re.I):
            continue
        if url not in out:
            out.append(url)
    return out[:2]


# ------------------------------------------------------------------ fetchers

_arxiv_last = [0.0]
_arxiv_lock = threading.Lock()


def arxiv_fetch(url: str) -> bytes:
    """One request to arXiv at a time, three seconds apart, whatever the number of workers."""
    with _arxiv_lock:
        wait = 3.0 - (time.time() - _arxiv_last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            return common.fetch(url, tries=2, timeout=60)
        finally:
            _arxiv_last[0] = time.time()


RAW_HTML = common.RAW / "paper_links" / "arxiv_html"     # the links stage keeps the raw page here; one download serves both


def _paper_html(arxiv: str) -> dict:
    kept = RAW_HTML / f"{arxiv.replace('/', '_')}.html.gz"
    if kept.exists() and kept.stat().st_size > 0:
        body = gzip.decompress(kept.read_bytes())
    else:
        body = arxiv_fetch(f"https://arxiv.org/html/{arxiv}")
        if b"ltx_" in body:
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_bytes(gzip.compress(body))
    text = drop_references(html_to_text(body.decode("utf-8", "replace"))) if b"ltx_" in body else ""
    if len(text) < 4000:
        raise common.FetchError(f"https://arxiv.org/html/{arxiv}", None, "no HTML version of the paper")
    return {"text": text, "via": "arxiv html"}


def _paper_pdf(arxiv: str) -> dict:
    url = f"https://arxiv.org/pdf/{arxiv}"
    if not shutil.which("pdftotext"):
        raise common.FetchError(url, None, "pdftotext is not installed")
    body = arxiv_fetch(url)
    text = drop_references(pdf_to_text(body)) if body[:4] == b"%PDF" else ""
    if len(text) < 4000:
        raise common.FetchError(url, None, "the PDF gave no text")
    return {"text": text, "via": "arxiv pdf"}


def _paper_abstract(arxiv: str) -> dict:
    url = f"https://export.arxiv.org/api/query?id_list={arxiv}"
    feed = arxiv_fetch(url).decode("utf-8", "replace")
    entry = re.search(r"<entry>.*?</entry>", feed, re.S)
    title = re.search(r"<title>(.*?)</title>", entry.group(0), re.S) if entry else None
    summary = re.search(r"<summary>(.*?)</summary>", entry.group(0), re.S) if entry else None
    if not summary or len(summary.group(1).strip()) < 100:
        raise common.FetchError(url, None, "the arXiv API returned no abstract")
    squash = lambda s: re.sub(r"\s+", " ", html_lib.unescape(s)).strip()
    return {"text": (squash(title.group(1)) + "\n" if title else "") + squash(summary.group(1)), "via": "arxiv abstract"}


def paper(arxiv: str, cache: Cache, notes: list[str]) -> dict | None:
    """The paper as `{"url", "text", "via"}`: HTML, else PDF, else the abstract."""
    html_url, pdf_url, abs_url = (f"https://arxiv.org/html/{arxiv}", f"https://arxiv.org/pdf/{arxiv}", f"https://arxiv.org/abs/{arxiv}")
    for url in (html_url, pdf_url):                      # a full text already here is never fetched again
        entry = cache.get(url)
        if entry and entry.get("ok"):
            return entry
    abstract = cache.get(abs_url)
    if abstract and abstract.get("ok") and (cache.offline or cache.age(abstract) < ABSTRACT_DAYS):
        return abstract
    if cache.offline:
        return None
    quiet: list[str] = []
    got = cache.load(html_url, lambda: _paper_html(arxiv), None, quiet) or cache.load(pdf_url, lambda: _paper_pdf(arxiv), None, quiet)
    if not got:
        got = cache.load(abs_url, lambda: _paper_abstract(arxiv), ABSTRACT_DAYS, quiet)
        notes.extend(quiet)                                # say why only the abstract (or nothing) was read
    return got


def _repo(repo: str) -> dict:
    """README text and top-level file names of a GitHub repository."""
    files: list[str] = []
    readme, error = "", None
    try:
        listing = common.fetch_json(f"https://api.github.com/repos/{repo}/contents", headers=common.github_headers(), tries=2, timeout=40)
        entries = [e for e in listing if isinstance(e, dict)] if isinstance(listing, list) else []
        files = [e["name"] + ("/" if e.get("type") == "dir" else "") for e in entries][:80]
        docs = {e["name"].lower(): e for e in entries if e.get("download_url")}
        first = next((docs[n] for n in ("readme.md", "readme.rst", "readme", "readme.txt") if n in docs), None)
        if first:
            readme = common.fetch_text(first["download_url"], tries=2, timeout=40)
    except common.FetchError as err:
        error = err
        if err.status == 404:
            raise
    if not readme and (error or not files):
        for name in ("README.md", "readme.md", "README.rst"):
            try:
                readme = common.fetch_text(f"https://raw.githubusercontent.com/{repo}/HEAD/{name}", tries=1, timeout=40)
                break
            except common.FetchError as err:
                error = error or err
    if not readme and not files:
        raise error or common.FetchError(f"https://github.com/{repo}", None, "no README and no file list")
    return {"text": clean_readme(readme[:200_000]), "files": files}


def result_files(repo, readme):
    """Small results and protocol files named by the project itself."""
    names = re.findall(r"(?<![\w./-])(?:\./)?((?:[\w-]+/)*[\w.-]+\.(?:csv|tsv|json|md|py))\b",
                       readme.get("text", ""), re.I)
    paths = dict.fromkeys([*names, *readme.get("files", [])])
    matches = [p for p in paths if re.fullmatch(
        r"(?:[\w-]+/)*(?:(?:leaderboard|summary|scores?|results?)\.(?:csv|tsv|json|md)|"
        r"(?:scoring|grader|metrics?|protocol|evaluation)\.(?:md|py))", p, re.I)]
    for path in sorted(matches, key=lambda p: Path(p).stem.lower() in ("results", "scores"))[:2]:
        yield f"https://raw.githubusercontent.com/{repo}/HEAD/{path}"


def _result_file(url):
    text = common.fetch_text(url, timeout=20, tries=2)
    if len(text) > PAGE_LIMIT:
        raise common.FetchError(url, None, "too large to include as a complete table")
    return {"text": text}


def _hf_card(dataset: str) -> dict:
    headers = {"Authorization": "Bearer " + os.environ["HF_TOKEN"]} if os.environ.get("HF_TOKEN") else {}
    url = f"https://huggingface.co/datasets/{dataset}/raw/main/README.md"
    raw = common.fetch_text(url, headers=headers, tries=2, timeout=40)
    text = clean_readme(raw, CARD_LIMIT)
    # Dataset cards can label splits more precisely in their machine-readable metadata.
    header = re.match(r"\A---\n(.*?)\n---\n", raw, re.S)
    if header and "dataset_info:" in header[1]:
        text = (header[1] + "\n" + text)[:CARD_LIMIT]
    if not text:
        raise common.FetchError(url, None, "the dataset card is empty")
    return {"text": text}


def release_feed(bench):
    repo = repo_of(bench)
    if repo and bench.get("relation") == "version" and re.search(r"\d$", bench["name"]):
        return f"https://api.github.com/repos/{repo}/releases"


def _releases(url):
    entries = common.fetch_json(url, headers=common.github_headers(), timeout=30, tries=2)
    return {"releases": [
        {"url": entry["html_url"], "tag": entry["tag_name"],
         "text": clean_readme(f"{entry['tag_name']} {entry.get('name') or ''}\n{entry.get('body') or ''}", 6000)}
        for entry in entries if entry.get("html_url") and entry.get("tag_name") and not entry.get("draft")
    ]}


def release_notes(bench, cache, age, notes):
    """A matching tag selects reading material. It cannot identify an evaluation on its own."""
    feed = release_feed(bench)
    if not feed:
        return []
    page = cache.load(feed, lambda: _releases(feed), age, notes)
    number = re.search(r"(?<!\d)(\d+(?:\.\d+)*)$", bench["name"])
    if not page or not number:
        return []
    pattern = re.compile(r"(?<![\d.])" + re.escape(number[1]) + r"(?:\.0)*(?!\d|\.\d)")
    return [r for r in page["releases"] if pattern.search(r["tag"])][:3]


def _page(url: str) -> dict:
    body = common.fetch(url, headers={"User-Agent": BROWSER_UA, "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.5"}, tries=2, timeout=40)
    if body[:4] == b"%PDF":
        text = drop_references(pdf_to_text(body))
        if len(text) < PAGE_MIN:
            raise common.FetchError(url, None, "a PDF that gave no text")
        return {"text": text, "kind": "pdf"}
    text = html_to_text(body[:3_000_000].decode("utf-8", "replace"))
    if len(text) < PAGE_MIN:
        raise common.FetchError(url, None, f"only {len(text)} characters of text (a script-rendered page)")
    return {"text": text[:PAGE_LIMIT * 3], "kind": "html"}


# ------------------------------------------------------------------ the packet

def sources(bench: dict) -> list[tuple[str, float | None]]:
    """Every address a packet for this benchmark may read, with its refetch age."""
    out: list[tuple[str, float | None]] = []
    if repo_of(bench):
        out.append((f"https://github.com/{repo_of(bench)}", README_DAYS))
    if hf_of(bench):
        out.append((f"https://huggingface.co/datasets/{hf_of(bench)}", README_DAYS))
    out += [(url, README_DAYS) for url in page_links(bench)]
    return out


def has_material(packet: dict) -> bool:
    """A catalogue summary or file listing alone is insufficient for review."""
    return packet["readable"] and any(packet["chars"].get(k) for k in
                                      ("paper", "abstract", "readme", "page", "card"))


def source_urls(bench: dict) -> list[str]:
    urls = [url for url, _ in sources(bench)]
    urls.extend(bench.get("edition_descriptions", {}))
    paper_id = arxiv_of(bench)
    if paper_id:
        urls.append(f"https://arxiv.org/abs/{paper_id}")
    return sorted(set(urls))


def needs_refresh(bench: dict, cache: Cache, web_age=README_DAYS) -> bool:
    """Is some source of this benchmark not cached yet, or old enough to fetch again?"""
    arxiv = arxiv_of(bench)
    if arxiv:
        full = any((cache.get(f"https://arxiv.org/{kind}/{arxiv}") or {}).get("ok") for kind in ("html", "pdf"))
        if not full and not cache.fresh(f"https://arxiv.org/abs/{arxiv}", ABSTRACT_DAYS):
            return True
    feed = release_feed(bench)
    return bool(feed and not cache.fresh(feed, web_age)) or any(
        not cache.fresh(url, min(age, web_age)) for url, age in sources(bench))


def build(bench: dict, cache: Cache | None = None, *, web_age=README_DAYS, repo_changed=False) -> dict:
    """Fetch (or take from the cache) what there is to read and lay it out as one text."""
    cache = cache or Cache()
    notes: list[str] = []
    name = bench.get("name") or bench.get("key") or bench["id"]
    read: dict = {"paper": False, "paper_chars": 0, "readme": False, "readme_chars": 0, "pages": []}
    parts: list[tuple[str, str, str, str]] = []            # (kind, heading, text, url)
    descriptions = bench.get("edition_descriptions", {})
    for url, text in sorted(descriptions.items()):
        parts.append(("page", f"EVALUATION DESCRIPTION OR REPORT ({url})", text[:PAGE_LIMIT], url))
        read["pages"].append(url)
    pages = page_links(bench)
    for entry in release_notes(bench, cache, web_age, notes):
        url = entry["url"]
        parts.append(("page", f"RELEASE NOTES ({url})", entry["text"], url))
        read["pages"].append(url)
        # The release announcement often explains the change better than the list of commits.
        article = re.search(r"(?im)\b(?:release blog|blog post|announcement)\b[\]: (]+(https://[\w.-]+\.[a-z]+/[\w./-]+)", entry["text"])
        if article and article[1] not in pages:
            pages.insert(0, article[1])

    paper_part = None
    arxiv = arxiv_of(bench)
    if arxiv:
        got = paper(arxiv, cache, notes)
        if got:
            full = got["via"] != "arxiv abstract"
            paper_part = ("paper" if full else "abstract",
                          f"PAPER (arXiv {arxiv}, full text)" if full else f"PAPER ABSTRACT (arXiv {arxiv}; the full text could not be read)",
                          got["text"], got["url"])
            read["pages"].append(got["url"])
            read["via"] = got["via"]
    repo = repo_of(bench)
    if repo:
        read["repo_requested"] = repo
        url = f"https://github.com/{repo}"
        got = cache.load(url, lambda: _repo(repo), 0 if repo_changed else web_age, notes)
        if got:
            if got.get("text"):
                parts.append(("readme", f"README (github.com/{repo})", got["text"][:README_LIMIT], url))
            if got.get("files"):
                parts.append(("files", f"REPOSITORY FILES (top level of github.com/{repo})", " ".join(got["files"]), url))
            read["pages"].append(url)
            for ref in result_files(repo, got):
                file = cache.load(ref, lambda u=ref: _result_file(u), web_age, notes)
                if file and file["text"]:
                    parts.append(("page", f"PROJECT FILE ({ref})", file["text"], ref))
                    read["pages"].append(ref)
    dataset = hf_of(bench)
    if dataset:
        url = f"https://huggingface.co/datasets/{dataset}"
        got = cache.load(url, lambda: _hf_card(dataset), web_age, notes)
        if got:
            parts.append(("card", f"DATASET CARD (huggingface.co/datasets/{dataset})", got["text"][:CARD_LIMIT], url))
            read["pages"].append(url)
    for url in pages[:3]:
        got = cache.load(url, lambda u=url: _page(u), web_age, notes)
        if not got:
            continue
        if got.get("kind") == "pdf" and not paper_part:
            paper_part = ("paper", f"PAPER ({url}, full text)", got["text"], url)
            read["via"] = "pdf"
        else:
            parts.append(("page", f"PAGE ({url})", got["text"][:PAGE_LIMIT], url))
        read["pages"].append(url)

    if not paper_part:
        # Project pages sometimes carry the only links to an evaluation's original papers.
        links = dict.fromkeys(ref for _, _, text, _ in parts
                              for ref in re.findall(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5}(?:v\d+)?)", text))
        for ref in list(links)[:2]:
            linked = paper(ref, cache, notes)
            if linked and linked["url"] not in read["pages"]:
                text = paper_excerpt(linked["text"], TOTAL_LIMIT // 3)
                parts.append(("page", f"LINKED PAPER (arXiv {ref})", text, linked["url"]))
                read["pages"].append(linked["url"])

    # Cap the total: the paper first, but README, card and pages keep a share when the paper is long.
    cut: list[str] = []
    others = sum(len(t) for _, _, t, _ in parts)
    laid: list[tuple[str, str, str, str]] = []
    left = TOTAL_LIMIT
    if paper_part:
        kind, heading, text, url = paper_part
        original = len(text)
        text = paper_excerpt(text, TOTAL_LIMIT - min(others, OTHERS_RESERVED))
        if len(text) < original:
            cut.append(f"paper excerpts: {len(text)} of {original} characters")
            heading = heading.replace("full text", "excerpts")
        laid.append((kind, heading, text, url))
        left -= len(text)
        if kind == "paper":
            read.update(paper=True, paper_chars=len(text))
    for kind, heading, text, url in parts:
        if left <= 200:
            cut.append(f"{heading.split(' (')[0].lower()} left out for length")
            continue
        if len(text) > left:
            cut.append(f"{heading.split(' (')[0].lower()} cut at {left} of {len(text)} characters")
            text = text[:left] + "\n[cut here for length]"
        laid.append((kind, heading, text, url))
        left -= len(text)
        if kind == "readme":
            read.update(readme=True, readme_chars=len(text))
    if cut:
        read["cut"] = cut
    missing = [url for url, _ in sources(bench) if url not in read["pages"]]
    if arxiv and not any(url.startswith("https://arxiv.org/") for url in read["pages"]):
        missing.append(f"https://arxiv.org/abs/{arxiv}")
    if missing:
        read["missing"] = missing

    fetched = sum(len(t) for _, _, t, _ in laid)
    summary = re.sub(r"\s+", " ", bench.get("summary") or "").strip()
    readable = fetched >= FETCHED_MIN or len(summary) >= SUMMARY_MIN or bool(descriptions)
    links = [l.get("url", "") for l in (bench.get("links") or []) if l.get("url")][:8]
    head = [f"# BENCHMARK: {name}"]
    parent = bench.get("parent") or bench.get("proposed_parent")
    if parent:
        head.append("Check the proposed relationship. Review only the named evaluation, even on a shared page.")
    if related := bench.get("related_evaluations"):
        head.append("Related catalogue entries: " + ", ".join(related))
        head.append("Identify whether this title denotes a specific evaluation or the whole family. "
                    "Use the original only when its tasks and scoring are documented. "
                    "A family landing page or a successor's results alone cannot define a main set. "
                    "If unresolved, omit main and explain what the sources identify.")
    if links:
        head.append("Links: " + " ; ".join(links))
    if summary:
        head.append("\n## DESCRIPTION (from the catalogue)\n" + summary)
    text = "\n".join(head)
    sections, chars = [], {}
    for i, (kind, heading, body, url) in enumerate(laid, 1):
        label = f"[s{i}] " if kind != "files" else ""
        text += f"\n\n## {label}{heading}\n"
        sections.append((kind, url, len(text), len(text) + len(body)))
        text += body
        chars[kind] = chars.get(kind, 0) + len(body)
    chars["total"] = len(text)
    digest = common.digest(parent, text) if parent else common.digest(text)
    return {"id": bench["id"], "name": name, "parent_id": parent, "text": text, "input": digest, "read": read,
            "readable": readable, "chars": chars, "notes": notes, "sections": sections}


def unreadable_row(packet: dict, backend: str, prompt_version: str) -> dict:
    """The row stored, without a model call, for a benchmark with nothing to read."""
    return {"id": packet["id"], "judged_at": common.today().isoformat(),
            "judged_by": {"backend": backend, "model": None, "prompt": prompt_version},
            "input": packet["input"], "read": packet["read"], "include": "unreadable", "highlight": None,
            "why_not": "No paper, README or project page could be read; only a title or a one-line description.",
            "problem": None, "design": None, "tasks_count": None,
            "release": {"tasks": "not_stated", "tasks_url": None, "subsets": [], "trajectories": "not_stated", "oracle": "not_stated",
                        "verifier": [], "verifier_note": None, "origin": [], "origin_note": None, "reformed_from": []},
            "harbor_format": {"value": "not_stated", "quote": None, "url": None}, "best_reported": None, "quotes": {},
            "note": "nothing to read"}
