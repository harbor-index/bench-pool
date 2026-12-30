"""Numbered evidence blocks for model reports. Only read fixed public chart hosts."""

from __future__ import annotations

import hashlib
import http.client
import os
import time
from html.parser import HTMLParser
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from bp import common
from bp.collect import reports

HOSTS = {
    "assets.claude.com",
    "storage.googleapis.com",
    "images.ctfassets.net",
    "kimi-img.kimi.ai",
    "statics.kimi.ai",
    "qianwen-res.oss-accelerate-overseas.aliyuncs.com",
}
CHART = re.compile(r"benchmark|chart|compar|evaluat|leaderboard|performance|accuracy", re.I)
SPACE = re.compile(r"\s+")
LIMIT = 18000
IMAGE_LIMIT = 8_000_000
IGNORED = {"script", "style", "noscript", "svg", "nav", "footer", "template"}
PARAGRAPHS = {"div", "p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "figure", "figcaption"}


def clean(text):
    return SPACE.sub(" ", text.replace("\u200b", "")).strip()


class Article(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ignore = 0
        self.buf = []
        self.blocks = []
        self.image_count = 0
        self.parts = {}
        self.table = 0
        self.table_depth = 0
        self.table_blocks = set()

    def flush(self):
        s = clean(" ".join(self.buf))
        if s:
            self.blocks.append(s)
            block = {"text": s}
            self.parts[f"block-{len(self.blocks)}"] = block
            if self.table_depth:
                self.table_blocks.add(len(self.blocks))
                block["table"] = self.table
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in IGNORED:
            self.ignore += 1
        if self.ignore:
            return
        if tag == "table":
            self.flush()
            if not self.table_depth:
                self.table += 1
            self.table_depth += 1
        if self.table_depth:
            # Keep cell boundaries and spans, without inferring a model column.
            if tag in ("tr", "caption"):
                self.flush()
            if tag in ("caption", "td", "th"):
                spans = "".join(
                    f" {k}={v}" for k, v in attrs if k in ("rowspan", "colspan") and v and v.isdecimal()
                )
                self.buf.append(f"<{tag}{spans}>")
        elif tag in PARAGRAPHS:
            self.flush()
        if tag == "img":
            a = dict(attrs)
            url = a.get("src") or ""
            alt = a.get("alt") or ""
            if CHART.search(alt) and url:
                self.image_count += 1
                self.parts[f"chart-{self.image_count}"] = {"asset": url, "alt": alt[:180]}

    def handle_endtag(self, tag):
        if tag in IGNORED:
            self.ignore = max(0, self.ignore - 1)
        if self.ignore:
            return
        if self.table_depth:
            if tag in ("caption", "td", "th"):
                self.buf.append(f"</{tag}>")
            if tag in ("tr", "caption", "table"):
                self.flush()
            if tag == "table":
                self.table_depth -= 1
        elif tag in PARAGRAPHS:
            self.flush()

    def handle_data(self, data):
        if not self.ignore:
            self.buf.append(data)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def allowed_image(url):
    try:
        parsed = urllib.parse.urlsplit(url)
        return parsed.scheme == "https" and parsed.netloc in HOSTS
    except ValueError:
        return False


def image_bytes(url, offline):
    if not allowed_image(url):
        return None
    path = common.RAW / "release-images" / hashlib.sha256(url.encode()).hexdigest()
    cached = path.is_file()
    if cached:
        with path.open("rb") as f:
            data = f.read(IMAGE_LIMIT + 1)
    elif offline:
        return None
    else:
        req = urllib.request.Request(url, headers={"User-Agent": common.UA})
        with urllib.request.build_opener(NoRedirect).open(req, timeout=12) as res:
            data = res.read(IMAGE_LIMIT + 1)
    webp = data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    if len(data) > IMAGE_LIMIT or not (webp or data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"))):
        return None
    if not cached:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return data


def ocr(data):
    """Return only recognized words. Spatial relationships require the image."""
    if shutil.which("tesseract"):
        cmd = ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11"]
        raw = subprocess.run(cmd, input=data, capture_output=True, check=True, timeout=35).stdout
        return raw.decode(errors="replace").strip()
    if sys.platform == "darwin" and shutil.which("swift"):
        with tempfile.NamedTemporaryFile() as f:
            f.write(data)
            f.flush()
            cmd = ["swift", str(Path(__file__).with_name("release_ocr.swift")), f.name]
            raw = subprocess.run(cmd, capture_output=True, timeout=60, check=True).stdout.decode(
                errors="replace"
            )
            return "\n".join(line.split(" ", 2)[-1] for line in raw.splitlines())
    return ""


def pdf_pages(raw):
    """Check Poppler's separators against physical pages. Embedded form feeds
    can otherwise shift every subsequent source link."""
    info = subprocess.run(
        ["pdfinfo", "-"],
        input=raw,
        capture_output=True,
        timeout=12,
        check=True,
        env={**os.environ, "LC_ALL": "C"},
    ).stdout
    match = re.search(rb"(?m)^Pages:\s+(\d+)", info)
    if not match:
        raise ValueError("No physical page count")
    count = min(200, int(match[1]))

    def extract(first, last, timeout):
        cmd = ["pdftotext", "-layout", "-f", str(first), "-l", str(last), "-", "-"]
        return subprocess.run(cmd, input=raw, capture_output=True, check=True, timeout=timeout).stdout.decode(
            errors="replace"
        )

    text = extract(1, count, 40)
    pages = text.removesuffix("\f").split("\f")
    if len(pages) == count:
        return pages
    deadline = time.monotonic() + 45
    return [
        extract(i, i, max(0.1, deadline - time.monotonic())).replace("\f", " ") for i in range(1, count + 1)
    ]


def select(blocks, names):
    """Spend a limited budget on matches and context, then restore source order."""
    if len(blocks) <= 50 and sum(len(b["text"]) for b in blocks.values()) <= LIMIT:
        return blocks

    names = {reports.key(n) for n in names}

    def named(text):
        norm = reports.key(text)
        return any(n and n in norm for n in names)

    items = list(blocks.items())
    hits = {i for i, (_, b) in enumerate(items) if named(b["text"])}
    nearby = {j for i in hits for j in range(i - 2, i + 3)}
    tables = {items[i][1]["table"] for i in hits if "table" in items[i][1]}
    headings = {}
    for i, (_, b) in enumerate(items):
        if b.get("table") in tables and not b["text"].startswith("<caption"):
            headings.setdefault(b["table"], i)

    def rank(i):
        _, b = items[i]
        # A row label can also be a <th>. A column heading identifies the model.
        heading = i in headings.values() or (b.get("table") in tables and b["text"].startswith("<caption"))
        value = "table" not in b or "<td" in b["text"]
        return heading, "asset" in b, i in hits, value and i in hits, i - 1 in hits or i + 1 in hits, i in nearby

    # Reserve space for each matching page. A protocol and its table often occur far apart.
    pages = {i for i in hits if items[i][0].startswith("page-")}
    page_limit = min(6500, LIMIT // len(pages)) if pages else 6500
    chosen = {}
    remaining = LIMIT
    for i in sorted(range(len(items)), key=rank, reverse=True):
        key, block = items[i]
        text = block["text"]
        size = min(remaining, page_limit if i in pages else 6500)
        if len(text) > size:
            # Leave room on both sides of a mention, even late in a long page.
            start = 0
            if i in hits:
                step = max(1, size // 8)
                for j in range(0, len(text), step):
                    if named(text[j : j + 2 * step]):
                        start = min(max(0, j - 2 * step), len(text) - size)
                        break
            block = {**block, "text": text[start : start + size], "line": text.count("\n", 0, start) + 1}
        chosen[key] = block
        remaining -= len(block["text"])
        if remaining < 100 or len(chosen) >= 50:
            break
    return {key: chosen[key] for key in blocks if key in chosen}


def material(raw, names, charts=False, offline=True, vision=False):
    """Block IDs always refer to the unranked source. Vision attachments are opt-in."""
    blocks = {}
    notes = []
    if raw.startswith(b"%PDF"):
        for i, page in enumerate(pdf_pages(raw), 1):
            if page.strip():
                blocks[f"page-{i}"] = {"text": page.replace("\u200b", "").strip("\n")}
    else:
        html = Article()
        html.feed(raw.decode(errors="replace"))
        html.close()
        html.flush()
        remaining = 3 if charts else 0
        for key, block in html.parts.items():
            if "asset" in block:
                url = block["asset"]
                if not remaining or not allowed_image(url):
                    continue
                remaining -= 1
                data = None
                try:
                    data = image_bytes(url, offline)
                    text = ocr(data).strip() if data else ""
                except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError):
                    text = ""
                if not data or not (text or vision):
                    notes.append(f"{key} unavailable")
                    continue
                block.update(text=text[:3000], asset_sha256=hashlib.sha256(data).hexdigest())
                if vision:
                    block["image"] = data
            blocks[key] = block
    return select(blocks, names), notes
