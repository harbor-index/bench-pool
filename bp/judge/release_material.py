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


def clean(text):
    return SPACE.sub(" ", text.replace("\u200b", "")).strip()


class Article(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ignore = 0
        self.buf = []
        self.blocks = []
        self.images = []
        self.table_depth = 0
        self.table_blocks = set()

    def flush(self):
        s = clean(" ".join(self.buf))
        if s:
            self.blocks.append(s)
            if self.table_depth:
                self.table_blocks.add(len(self.blocks))
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer", "template"):
            self.ignore += 1
        if self.ignore:
            return
        if tag == "table":
            self.flush()
            self.table_depth += 1
        if tag in ("div", "p", "li", "tr", "h2", "h3", "br", "figure"):
            self.flush()
        if tag == "img":
            a = dict(attrs)
            url = a.get("src") or ""
            alt = a.get("alt") or ""
            if CHART.search(alt) and url:
                self.images.append((url, alt))

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "nav", "footer", "template"):
            self.ignore = max(0, self.ignore - 1)
        if tag == "table" and not self.ignore:
            self.flush()
            self.table_depth = max(0, self.table_depth - 1)
        if not self.ignore and tag in ("p", "div", "li", "tr", "figure"):
            self.flush()

    def handle_data(self, data):
        if not self.ignore:
            self.buf.append(data)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def image_bytes(url, offline):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in HOSTS:
        return None
    path = common.RAW / "release-images" / hashlib.sha256(url.encode()).hexdigest()
    if path.exists():
        return path.read_bytes()
    if offline:
        return None
    req = urllib.request.Request(url, headers={"User-Agent": common.UA})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=12) as res:
        data = res.read(8000001)
    if len(data) > 8000000 or not data.startswith((b"\x89PNG", b"\xff\xd8", b"RIFF")):
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def chart_lines(items):
    """Match only isolated number/label pairs on the same vertical axis."""
    lines = [text for x, y, text in items]
    for x, y, value in items:
        if not reports.VALUE.fullmatch(value):
            continue
        column = [text for xx, yy, text in items if abs(xx - x) < 0.025 and yy < y - 0.03]
        if len(column) == 1 and re.search("[A-Za-z]", column[0]):
            lines.append(f"Aligned column: {column[0]} = {value}")
    return "\n".join(lines)


def ocr(data):
    items = []
    if shutil.which("tesseract"):
        cmd = ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11", "tsv"]
        raw = subprocess.run(cmd, input=data, capture_output=True, check=True, timeout=35).stdout.decode(
            errors="replace"
        )
        groups = {}
        width = height = None
        for line in raw.splitlines()[1:]:
            cols = line.split("\t", 11)
            if len(cols) != 12:
                continue
            x, y, w, h = map(int, cols[6:10])
            if cols[0] == "1":
                width, height = max(1, w), max(1, h)
            if cols[0] == "5" and width and height:
                groups.setdefault(tuple(cols[1:5]), []).append((x, y, x + w, cols[-1]))
        for row in groups.values():
            items.append(
                ((row[0][0] + row[-1][2]) / 2 / width, 1 - row[0][1] / height, " ".join(r[3] for r in row))
            )
    elif sys.platform == "darwin" and shutil.which("swift"):
        with tempfile.NamedTemporaryFile() as f:
            f.write(data)
            f.flush()
            cmd = ["swift", str(Path(__file__).with_name("release_ocr.swift")), f.name]
            raw = subprocess.run(cmd, capture_output=True, timeout=60, check=True).stdout.decode(
                errors="replace"
            )
            for line in raw.splitlines():
                y, x, text = line.split(" ", 2)
                items.append((float(x), float(y), text))
    return chart_lines(items)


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


def material(raw, names, charts=False, offline=True):
    """Choose relevant passages and pages. Block IDs always refer to the unranked source."""
    blocks = {}
    notes = []
    if raw.startswith(b"%PDF"):
        for i, page in enumerate(pdf_pages(raw), 1):
            if page.strip():
                blocks[f"page-{i}"] = {"text": page.replace("\u200b", "").strip("\n")[:6500]}
    else:
        html = Article()
        html.feed(raw.decode(errors="replace"))
        html.close()
        html.flush()
        blocks = {
            f"block-{i}": {"text": s[:2500]}
            for i, s in enumerate(html.blocks, 1)
            if i not in html.table_blocks and len(s) > 20
        }
        if charts:
            eligible = [
                (i, url, alt)
                for i, (url, alt) in enumerate(html.images, 1)
                if urllib.parse.urlsplit(url).netloc in HOSTS
            ]
            for i, url, alt in eligible[:3]:
                try:
                    data = image_bytes(url, offline)
                    text = ocr(data) if data else ""
                except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError):
                    text = ""
                if not text.strip():
                    notes.append(f"chart-{i} unavailable")
                    continue
                blocks[f"chart-{i}"] = {
                    "text": text[:3000],
                    "alt": alt[:180],
                    "asset": url,
                    "asset_sha256": hashlib.sha256(data).hexdigest(),
                }

    def rank(k):
        text = blocks[k]["text"]
        norm = reports.key(text)
        score = sum(1 for n in names if len(n) >= 4 and n in norm)
        return (k.startswith("chart-"), score, bool(re.search(r"\d[.%]", text)), bool(CHART.search(text)))

    chosen = {}
    remaining = LIMIT
    for k in sorted(blocks, key=rank, reverse=True):
        block = blocks[k]
        if not k.startswith("chart-") and (not rank(k)[1] or not re.search(r"\d", block["text"])):
            continue
        if len(block["text"]) > remaining:
            continue
        chosen[k] = block
        remaining -= len(block["text"])
        if remaining < 100 or len(chosen) >= 50:
            break
    return chosen, notes
