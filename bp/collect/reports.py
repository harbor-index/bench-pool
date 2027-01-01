"""Match model columns in release tables for score review."""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import time
import unicodedata
import http.client
import urllib.parse
import urllib.request
import zlib

from bp import common

MAX_BYTES = 16_000_000
VALUE = re.compile(r"(?:100|\d{1,4})(?:\.\d+)?%?")
# Only discard explicit inference settings, never model variants like mini or Pro.
SETTING = re.compile(
    r"(?:\s*\(|\s+)(?:non[- ]?thinking|thinking|xhigh|high|low|medium|max|extended thinking)\)?$", re.I
)


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.table = self.row = self.cell = None
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
            if self.depth == 1:
                self.table = []
                self.caption = ""
                self.skip = 0
            else:
                self.table = None
        if self.table is None:
            return
        if tag == "caption":
            self.cell = []
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            # A merged cell can shift later model columns. Skip the entire affected
            # range but preserve row numbers and unrelated sections of the table.
            for k, v in attrs:
                if k in ("rowspan", "colspan") and v != "1":
                    if not v or not v.isdecimal() or len(v) > 5 or int(v) < 1:
                        self.table = None
                        return
                    self.skip = max(self.skip, int(v) if k == "rowspan" else 1)
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None and self.table is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if tag == "table":
            self.depth = max(0, self.depth - 1)
            if self.table:
                self.tables.append((self.caption, self.table))
            self.table = self.row = self.cell = None
        if self.table is None:
            return
        if tag in ("td", "th", "caption") and self.cell is not None:
            text = " ".join(" ".join(self.cell).split())
            if tag == "caption":
                self.caption = text
            else:
                self.row.append(text)
            self.cell = None
        if tag == "tr" and self.row is not None:
            self.table.append([] if self.skip else self.row)
            self.skip = max(0, self.skip - 1)
            self.row = None


def key(text):
    # Preserve decimal points and plus signs in model identifiers.
    return re.sub(r"[^\w.+*]|_", "", unicodedata.normalize("NFKC", text).casefold())


def model_names(model):
    variants = re.fullmatch(r"(.+?) \(([^()]+ / [^()]+)\)", model)
    names = [f"{variants[1]} {tier}" for tier in variants[2].split(" / ")] if variants else model.split(" / ")
    return [name.split(" (open weights:")[0] for name in names]


def own_header(header, model):
    clean = SETTING.sub("", header.strip())
    for name in model_names(model):
        if len(key(name)) >= 4 and (
            key(name) == key(header) or key(clean) in {key(name), key(name.replace("DeepSeek-", "DS-"))}
        ):
            return True
    return False


def extract(raw, card, names):
    if raw.startswith(b"%PDF"):
        return "pdf", []
    parser = Tables()
    parser.feed(raw.decode("utf8", "replace"))
    parser.close()
    hits = []
    for ti, (caption, table) in enumerate(parser.tables, 1):
        if len(table) < 2:
            continue
        header = next((r for r in table if r), [])
        context = " ".join(filter(None, [caption, *header[:1]]))[:600]
        own = [j for j, h in enumerate(header) if j and own_header(h, card["model"])]
        for ri, row in enumerate(table, 1):
            if not row or len(row) != len(header) or len(row[0]) > 120:
                continue
            label = row[0]
            norm = key(label)
            matches = [(len(k), rid) for k, rid in names.items() if norm.startswith(k)]
            if not matches:
                continue
            size, rid = max(matches)
            if not rid:
                continue
            # A longer row name may denote another protocol. Never collapse it to the base name.
            for j in own:
                if not VALUE.fullmatch(row[j]) or len(header[j]) > 120:
                    continue
                hits.append(
                    dict(
                        radar_id=rid,
                        label=label,
                        header=header[j],
                        context=context,
                        value=row[j],
                        table=ti,
                        row=ri,
                        column=j + 1,
                        qualified=len(norm) > size,
                    )
                )
    return ("table" if hits else "no_matching_cell"), hits


def cache_path(url):
    return common.RAW / "release-reports" / (hashlib.sha256(url.encode()).hexdigest() + ".gz")


def due(previous, today):
    # A restored cache can be missing or older than the committed metadata.
    # Refill it under the normal request budget, honouring error backoff.
    if previous["retry"] <= today.isoformat():
        return True
    if previous.get("last_error"):
        return False
    url = previous["card"]["url"]
    if not previous.get("sha256"):
        return not cache_path(url).is_file()
    try:
        return hashlib.sha256(read(url, offline=True)).hexdigest() != previous["sha256"]
    except (OSError, ValueError, EOFError):
        return True


def document_url(url):
    """Resolve a citation to the public paper without changing its identity in the catalogue."""
    match = re.fullmatch(r"https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/([0-9]+\.[0-9]+(?:v\d+)?)(?:\.pdf)?/?(?:[?#].*)?", url)
    if match:
        return "https://arxiv.org/pdf/" + match[1]
    if url.startswith("https://huggingface.co/") and url.endswith(".pdf"):
        return url.replace("/blob/", "/resolve/", 1)
    return url


def read(url, offline, *, path=None):
    p = path or cache_path(url)
    if offline:
        try:
            with gzip.open(p, "rb") as f:
                raw = f.read(MAX_BYTES + 1)
        except zlib.error as err:
            raise OSError("invalid cached report") from err
    else:
        if urllib.parse.urlsplit(url).scheme != "https":
            raise ValueError("https required")
        with urllib.request.urlopen(
            urllib.request.Request(document_url(url), headers={"User-Agent": common.UA}), timeout=16
        ) as r:
            raw = common.http_body(r.read(MAX_BYTES + 1), MAX_BYTES)
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("empty or oversized")
    if not offline:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(raw))
    return raw


def inventory(entries):
    cards = {}
    names = {}
    for b in entries:
        rid = b["radar_id"]
        # Prefer the registry's canonical names. Record differing aliases as qualifications.
        name = key(b["name"])
        if len(name) >= 4:
            names[name] = rid if names.get(name, rid) == rid else None
        for c in b.get("cards", []):
            if c.get("url") and c.get("model") and c.get("published"):
                cards[(c["url"], c["model"])] = c
    return cards, names


def label_words(text):
    return " " + re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", text).casefold()).strip() + " "


def searchable_label(title):
    length = len(key(title))
    return length >= 6 or length >= 4 and any(c.isdigit() for c in title)


def mentioned(raw, names):
    """Route a publication to other named evaluations, without attributing any result."""
    from bp.judge.packets import html_to_text
    from bp.judge.release_material import pdf_pages

    text = "\n".join(pdf_pages(raw)) if raw.startswith(b"%PDF") else html_to_text(raw.decode("utf8", "replace"))
    words = label_words(text)
    return sorted({rid for name, rid in names.items() if rid and name in words})


def review_rows(entries, reports):
    """Emit evidence for review only. A matching cell is not verified adoption."""
    cards, _ = inventory(entries)
    by_id = {b["radar_id"]: b for b in entries}
    listed = {(b["radar_id"], c.get("url")) for b in entries for c in b.get("cards", [])}
    for report in reports:
        c = report["card"]
        if cards.get((c["url"], c["model"])) != c:
            continue
        for cell in report["cells"]:
            rid = cell["radar_id"]
            if rid not in by_id:
                continue
            yield {
                **cell,
                **c,
                "benchmark": by_id[rid]["name"],
                "listed": (rid, c["url"]) in listed,
                "checked": report["checked"],
                "stale": bool(report.get("last_error")),
            }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--discover", action="store_true", help="also discover first-party release announcements")
    parser.add_argument("--strict", action="store_true", help="process the entire queue and require all accessible sources")
    parser.add_argument("--offline", action="store_true", help="reparse cached reports without fetching")
    parser.add_argument("--csv", type=Path, help="export the review queue from state without fetching")
    args = parser.parse_args(argv)
    state = args.state_dir
    path = state / "release_reports.jsonl"
    entries = common.read_json(state / "model_cards.json", {}).get("benchmarks", [])
    from bp.collect import announcements
    today = common.today()
    discovered = {}
    if args.discover and not (args.offline or args.csv):
        discovered = announcements.discover(entries, state, today)
    articles = announcements.unregistered(state, entries)
    entries = announcements.entries(state, entries, articles)
    if args.csv:
        import csv

        items = list(review_rows(entries, common.read_jsonl(path)))
        if not items:
            return 1
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=dict.fromkeys(k for item in items for k in item))
            writer.writeheader()
            for item in sorted(items, key=lambda r: (r["listed"], r["benchmark"], r["url"])):
                writer.writerow(
                    {
                        k: "'" + v
                        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                        else v
                        for k, v in item.items()
                    }
                )
        return 0
    cards, names = inventory(entries)
    labels = {}
    for b in [*entries, *common.read_jsonl(state / "benchmarks.jsonl")]:
        title = b["name"]
        if searchable_label(title):
            labels.setdefault(label_words(title), b.get("radar_id") or b["id"])
    if not cards:
        common.say('RESULT {"attempted":0,"ok":0,"failed":1}')
        return 1
    rows = {}
    queue = []
    old = common.by_id(common.read_jsonl(path))
    for (url, model), card in cards.items():
        rid = hashlib.sha256((url + "\n" + model).encode()).hexdigest()
        # Recency limits adoption signals, not previously reported results.
        try:
            if dt.date.fromisoformat(card["published"]) > today:
                continue
        except ValueError:
            continue
        prev = old.get(rid)
        article = articles.get(url, {})
        downloaded = article.get("checked", "") > (prev or {}).get("checked", "") and cache_path(url).is_file()
        cached = args.offline
        if prev and prev["card"] == card:
            rows[rid] = prev
            if not cached and not downloaded and not due(prev, today) and not (args.strict and prev.get("last_error")):
                if prev.get("last_error") or "targets" in prev:
                    continue
                cached = True
        queue.append((rid, card, cached, downloaded))
    queue.sort(key=lambda t: t[1]["published"], reverse=True)
    queue.sort(key=lambda t: rows.get(t[0], {}).get("retry", ""))
    batch = queue if args.strict else queue[: max(args.limit, 0)]
    failed = unavailable = 0
    for rid, card, cached, downloaded in batch:
        days = 7 if card["url"] in articles else 30
        record = dict(
            id=rid, card=card, checked=today.isoformat(), retry=(today + dt.timedelta(days=days)).isoformat()
        )
        try:
            raw = read(card["url"], cached or downloaded)
            digest = hashlib.sha256(raw).hexdigest()
            if cached and rid in rows:
                record = rows[rid]
                if record.get("sha256") != digest:
                    raise ValueError("cache differs from the last report")
            status, hits = extract(raw, card, names)
            record.update(status=status, cells=hits, sha256=digest, targets=mentioned(raw, labels))
        except (OSError, ValueError, EOFError, http.client.HTTPException, subprocess.SubprocessError) as err:
            failed += 1
            if cached:
                continue
            record = rows.get(rid, dict(record, cells=[]))
            if not record.get("sha256"):
                missing = getattr(err, "code", None) in (401, 403, 404, 410)
                record["status"] = "unavailable" if missing else "failed"
                unavailable += int(missing)
            record.update(last_error=str(err) or type(err).__name__, retry=(today + dt.timedelta(days=3)).isoformat())
        rows[rid] = record
        if not cached and not downloaded:
            time.sleep(0.5)
    common.write_jsonl(path, list(rows.values()))
    leads = list(review_rows(entries, rows.values()))
    common.say(
        "RESULT "
        + json.dumps(
            dict(
                unlisted_pairs=len({(c["url"], c["radar_id"]) for c in leads if not c["listed"]}),
                attempted=len(batch),
                ok=len(batch) - failed,
                failed=failed,
                unavailable=unavailable,
                pending=len(queue) - len(batch),
                feed_errors=sum(len(feed["errors"]) for feed in discovered.get("feeds", {}).values()),
                reports=len(rows),
                with_cells=sum(bool(r["cells"]) for r in rows.values()),
                cells=sum(len(r["cells"]) for r in rows.values()),
            )
        )
    )
    if args.strict:
        usable = any(r.get("sha256") and not r.get("last_error") for r in rows.values())
        return int(failed > unavailable or not usable)
    return int(bool(batch) and failed == len(batch))


if __name__ == "__main__":
    raise SystemExit(main())
