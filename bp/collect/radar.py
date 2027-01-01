"""Collect from Benchmark Radar: daily snapshots, leaderboard crawls, model cards, document scores.

Source: https://github.com/ktwu01/benchmark-radar (content CC BY-NC-SA 4.0).

    python3 -m bp.collect.radar              # everything that is new or due
    python3 -m bp.collect.radar --days 7     # snapshots: only look at the last 7 days
    python3 -m bp.collect.radar --no-epoch   # leave Epoch AI out of leaderboards.json

What it does
  1. daily snapshots `snapshots/YYYY-MM-DD.json` -> data/raw/snapshots/ (files on disk are kept;
     a day that is not upstream is recorded as missing, not as a failure)
  2. `leaderboard_snapshots.yml` (the manifest) and every CSV it lists -> data/raw/radar/leaderboards/,
     each checked against the row count and sha256 the manifest declares
  3. `model_cards.yml` and `benchmark_scores.yml` -> data/state/model_cards.json
  4. the crawls with a scores file, plus Epoch AI's Benchmarking Hub -> data/state/leaderboards.json

The yml files are cached under data/raw/radar/ and fetched again when older than a day. When a
refetch fails the copy on disk is used; when a file cannot be read at all, the state file that
depends on it is left as it was.

Scores keep their published units. Each leaderboard entry has all numeric results in
`scores` and a raw `top` for display. Eligibility is decided downstream.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import shutil
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common
from bp.common import FetchError, say, warn

BASE = "https://raw.githubusercontent.com/ktwu01/benchmark-radar/main/data"
FIRST_SNAPSHOT = dt.date(2026, 7, 23)
SNAPSHOTS = common.RAW / "snapshots"            # where the first version kept them; CI cache and resolve use it
RADAR = common.RAW / "radar"
BOARDS = RADAR / "leaderboards"
OLD_BOARDS = common.RAW / "leaderboards"        # first version's copies, reused instead of downloading again
YML = {
    "manifest": "leaderboard_snapshots.yml",
    "cards": "model_cards.yml",
    "scores": "benchmark_scores.yml",
    "dates": "catalog/benchmark_dates.yml",
}
EPOCH_URL = "https://epoch.ai/data/benchmark_data.zip"
EPOCH_ZIP = common.RAW / "epoch" / "benchmark_data.zip"
csv.field_size_limit(10**9)


# ------------------------------------------------------------------ a small YAML reader
# Enough for Radar's hand-written files: nested maps and lists by indentation, `- key: value`
# list items, quoted keys and values, one-line flow lists `[a, "b, c"]`, folded and literal
# block scalars (`>-`, `|`), plain and quoted scalars continued on deeper lines, comments.
# Radar reuses scalar dates through YAML anchors. Collections cannot be anchored here.

class YamlError(ValueError):
    pass


_KEY = re.compile(r"""^("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s"'\[\]{}#&*!|>%@`-][^#]*?|-[^\s#][^#]*?)\s*:(?:\s+(.*))?$""")
_NUM = re.compile(r"^[-+]?(?:\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+)$")
_BLOCK = re.compile(r"^([>|])([-+]?)\s*(?:#.*)?$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _blank(line: str) -> bool:
    s = line.strip()
    return not s or s.startswith("#")


def _uncomment(text: str) -> str:
    """Drop a trailing comment from a plain value: `#` counts only after white space."""
    m = re.search(r"(?:^|\s)#", text)
    return text[:m.start()].rstrip() if m else text.strip()


def _quoted_end(text: str) -> int:
    """Index just past the closing quote of a quoted scalar that starts at text[0]."""
    q, i = text[0], 1
    while i < len(text):
        c = text[i]
        if q == '"' and c == "\\":
            i += 2
            continue
        if c == q:
            if q == "'" and text[i + 1:i + 2] == "'":
                i += 2
                continue
            return i + 1
        i += 1
    raise YamlError(f"quote not closed: {text[:60]}")


def _unquote(text: str) -> str:
    if text[0] == "'":
        return text[1:-1].replace("''", "'")
    try:
        return json.loads(text)
    except ValueError:
        return text[1:-1].replace('\\"', '"').replace("\\\\", "\\")


def _plain(text: str):
    low = text.lower()
    if low in ("", "~", "null"):
        return None
    if low in ("true", "false"):
        return low == "true"
    if _NUM.match(text):
        return float(text) if re.search(r"[.eE]", text) else int(text)
    return text                                   # dates stay text


def _flow_list(text: str) -> list:
    """`[a, "b, c", 'd']` -> list. `text` starts at `[`; a trailing comment may follow `]`."""
    out, i, n = [], 1, len(text)
    while True:
        while i < n and text[i] in " ,":
            i += 1
        if i >= n:
            raise YamlError(f"list not closed: {text[:60]}")
        if text[i] == "]":
            return out
        if text[i] in "\"'":
            j = i + _quoted_end(text[i:])
            out.append(_unquote(text[i:j]))
        elif text[i] == "[":
            raise YamlError("nested flow lists are not supported")
        else:
            j = i
            while j < n and text[j] not in ",]":
                j += 1
            out.append(_plain(text[i:j].strip()))
        i = j


def _scalar(text: str):
    text = text.strip()
    if not text:
        return None
    if text[0] in "\"'":
        return _unquote(text[:_quoted_end(text)])
    if text[0] == "[":
        return _flow_list(text)
    if text[0] == "{":
        if _uncomment(text) == "{}":
            return {}
        raise YamlError(f"flow maps are not supported: {text[:60]}")
    return _plain(_uncomment(text))


class _Reader:
    def __init__(self, text: str):
        self.lines = text.replace("\t", "    ").splitlines()
        self.i = 0
        self.anchors = {}

    def skip(self) -> None:
        while self.i < len(self.lines) and _blank(self.lines[self.i]):
            self.i += 1

    def peek(self) -> str | None:
        self.skip()
        return self.lines[self.i] if self.i < len(self.lines) else None

    def block_scalar(self, style: str, chomp: str, parent: int) -> str:
        rows = []
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if line.strip() and _indent(line) <= parent:
                break
            rows.append(line)
            self.i += 1
        while rows and not rows[-1].strip():
            rows.pop()
        base = min((_indent(r) for r in rows if r.strip()), default=0)
        rows = [r[base:].rstrip() if r.strip() else "" for r in rows]
        if style == "|":
            body = "\n".join(rows)
        else:                                     # folded: a line break is a space, a blank line is a break
            body, gap = "", False
            for r in rows:
                if not r:
                    body += "\n"
                    gap = True
                else:
                    body += ("" if not body or gap else " ") + r
                    gap = False
        return body + ("" if chomp == "-" or not body else "\n")

    def value(self, rest: str | None, parent: int):
        """The value after `key:` or `- `; `parent` is the indent that key or dash sits at."""
        rest = (rest or "").strip()
        if not rest or rest.startswith("#"):
            nxt = self.peek()
            if nxt is None:
                return None
            ind = _indent(nxt)
            if ind > parent or (ind == parent and nxt.lstrip().startswith("- ")):
                return self.node(ind)
            return None
        m = _BLOCK.match(rest)
        if m:
            return self.block_scalar(m.group(1), m.group(2), parent)
        # A scalar may run on over deeper lines (long plain text, quoted text, a flow list).
        while self.i < len(self.lines):
            line = self.lines[self.i]
            if not line.strip():
                nxt = self.peek()
                if nxt is None or _indent(nxt) <= parent:
                    break
                continue
            if _indent(line) <= parent:
                break
            if line.lstrip().startswith("#") and rest[0] not in "\"'":
                self.i += 1
                continue
            if rest[0] not in "\"'[":
                if re.search(r":(\s|$)", line.strip()):    # YAML forbids `key: value` inside plain text
                    raise YamlError(f"line {self.i + 1}: unexpected indent: {line.strip()[:60]}")
                rest = _uncomment(rest)
            rest += " " + line.strip()
            self.i += 1
        if anchor := re.fullmatch(r"&([\w-]+)\s+(.+)", rest):
            name, scalar = anchor.groups()
            self.anchors[name] = _scalar(scalar)
            return self.anchors[name]
        if alias := re.fullmatch(r"\*([\w-]+)", rest):
            if alias[1] not in self.anchors:
                raise YamlError(f"unknown anchor: {rest}")
            return self.anchors[alias[1]]
        return _scalar(rest)

    def node(self, indent: int):
        line = self.peek()
        if line is None:
            return None
        return self.seq(indent) if re.match(r"-(\s|$)", line.lstrip()) else self.map(indent)

    def map(self, indent: int) -> dict:
        out: dict = {}
        while True:
            line = self.peek()
            if line is None or _indent(line) < indent:
                return out
            if _indent(line) > indent:
                raise YamlError(f"line {self.i + 1}: unexpected indent: {line.strip()[:60]}")
            body = line.strip()
            if re.match(r"-(\s|$)", body):
                return out
            m = _KEY.match(body)
            if not m:
                raise YamlError(f"line {self.i + 1}: not `key: value`: {body[:60]}")
            key = m.group(1)
            key = _unquote(key) if key[0] in "\"'" else key.strip()
            self.i += 1
            out[key] = self.value(m.group(2), indent)

    def seq(self, indent: int) -> list:
        out: list = []
        while True:
            line = self.peek()
            if line is None or _indent(line) != indent or not re.match(r"-(\s|$)", line.lstrip()):
                if line is not None and _indent(line) > indent:
                    raise YamlError(f"line {self.i + 1}: unexpected indent: {line.strip()[:60]}")
                return out
            body = line.strip()[1:]
            inner = indent + 1 + (len(body) - len(body.lstrip(" ")))
            body = body.strip()
            if body and not body.startswith("#") and body[0] not in "[{" and _KEY.match(body):
                # `- key: value`: a map whose keys line up with the first key.
                self.lines[self.i] = " " * inner + body
                out.append(self.map(inner))
            else:
                self.i += 1
                out.append(self.value(body, indent))


def parse_yaml(text: str):
    reader = _Reader(text)
    line = reader.peek()
    if line is None:
        return None
    out = reader.node(_indent(line))
    rest = reader.peek()
    if rest is not None:
        raise YamlError(f"line {reader.i + 1}: could not read: {rest.strip()[:60]}")
    return out


# ------------------------------------------------------------------ downloads

def load_yml(name: str, max_age_days: float = 1.0) -> tuple[str | None, str]:
    """Text of a Radar yml file and how it was got: fresh, cached, stale (refetch failed), failed."""
    path = RADAR / Path(name).name
    had = path.exists() and path.stat().st_size > 0
    before = path.stat().st_mtime if had else None
    try:
        body = common.cached(path, f"{BASE}/{name}", max_age_days=max_age_days)
        how = "cached" if had and path.stat().st_mtime == before else "fresh"
        return body.decode("utf-8"), how
    except FetchError as err:
        if had:
            warn(f"  radar: {name} refetch failed ({err.status or err.note}); using the copy on disk")
            return path.read_text(encoding="utf-8"), "stale"
        warn(f"  radar: {name} FAILED {err.status or err.note}")
        return None, "failed"


def get_snapshot(day: dt.date) -> str:
    dest = SNAPSHOTS / f"{day}.json"
    if dest.exists() and dest.stat().st_size > 0:
        return "kept"
    try:
        body = common.fetch(f"{BASE}/snapshots/{day}.json", timeout=120)
    except FetchError as err:
        return "missing" if err.status == 404 else f"failed: {err.status or err.note}"
    try:
        json.loads(body)
    except ValueError:
        return "failed: not json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(body)
    tmp.replace(dest)
    return "new"


def collect_snapshots(days: int | None) -> dict:
    today = common.today()
    start = FIRST_SNAPSHOT if not days else max(FIRST_SNAPSHOT, today - dt.timedelta(days=days - 1))
    wanted = [start + dt.timedelta(days=i) for i in range((today - start).days + 1)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(get_snapshot, wanted))
    out = {"days": len(wanted), "new": 0, "kept": 0, "missing": [], "failed": []}
    for day, status in zip(wanted, results):
        if status in ("new", "kept"):
            out[status] += 1
        elif status == "missing":
            out["missing"].append(day.isoformat())
        else:
            out["failed"].append(f"{day} {status}")
    have = sorted(p.stem for p in SNAPSHOTS.glob("*.json")) if SNAPSHOTS.exists() else []
    out["on_disk"] = len(have)
    out["latest"] = have[-1] if have else None
    say(f"  snapshots: {out['new']} new, {out['kept']} kept, {len(out['missing'])} not upstream, "
        f"{len(out['failed'])} failed; {len(have)} on disk" + (f" ({have[0]} .. {have[-1]})" if have else ""))
    return out


def get_board_file(rel: str, sha: str | None) -> Path:
    """One file the manifest lists. They are immutable copies, so a file on disk is kept."""
    name = Path(rel).name
    dest = BOARDS / name
    if not (dest.exists() and dest.stat().st_size > 0):
        dest.parent.mkdir(parents=True, exist_ok=True)
        old = OLD_BOARDS / name
        if old.exists() and old.stat().st_size > 0:
            shutil.copyfile(old, dest)
        else:
            body = common.fetch(f"{BASE}/{rel}", timeout=180)
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(body)
            tmp.replace(dest)
    if sha and hashlib.sha256(dest.read_bytes()).hexdigest() != sha:
        bad = dest.with_suffix(dest.suffix + ".bad")
        dest.replace(bad)                         # do not trust it next time either
        raise ValueError(f"{name}: sha256 differs from the manifest")
    return dest


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


# ------------------------------------------------------------------ leaderboards

def number(text) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


BENCH_URL = {"LLM Stats": "https://llm-stats.com/benchmarks/{id}"}
DATE_PREFIX = {"LLM Stats": "llm-stats", "Artificial Analysis": "artificial-analysis"}
BOARD_PAGES = {
    "Artificial Analysis": "https://artificialanalysis.ai/evaluations/",
    "Epoch AI": "https://epoch.ai/benchmarks/",
    "LLM Stats": "https://llm-stats.com/benchmarks/",
}


def _day(value) -> str | None:
    return str(value)[:10] if value not in (None, "") else None


def _context(row: dict, meta: dict) -> dict:
    result = {key: row[key] for key in ("row_id", "source_id", "model_id", "quote") if row.get(key)}
    for key in ("metric", "version", "protocol", "agent", "instrument", "split", "scope", "setting",
                "tools", "budget", "attempts", "max_steps"):
        value = row.get(key) or meta.get(key)
        if value:
            result[key] = value
    primary = row.get("primary")
    if primary in (None, ""):
        primary = meta.get("primary")
    flag = str(primary).strip().lower()
    if flag in ("true", "false"):
        result["primary"] = flag == "true"
    denominator = number(row.get("denominator") or meta.get("denominator"))
    if denominator is not None and denominator.is_integer():
        result["denominator"] = int(denominator)
    if row.get("reported_at"):
        result["reported_at"] = _day(row["reported_at"])
    url = row.get("source_url") or row.get("url")
    if url:
        result["url"] = url
    return result


def board_scores(rows: list[dict], meta: dict) -> dict:
    """Keep separate attempts and settings, even for the same model."""
    scores, models = [], set()
    for row in rows:
        score = number(row.get("score"))
        if score is None:
            continue
        model = row.get("model") or row.get("model_id") or ""
        models.add(row.get("model_id") or model)
        scale = number(row.get("scale") or row.get("benchmark_max_score") or row.get("max_score"))
        result = {"model": model, "org": row.get("organization") or None, "score": score,
                  "scale": scale if scale is not None else number(meta.get("scale") or meta.get("max_score")),
                  "unit": row.get("unit") or meta.get("unit"), "direction": row.get("direction") or meta.get("direction"),
                  "date": _day(row.get("score_date") or row.get("evaluation_date")
                               or row.get("run_date") or row.get("started_at")), **_context(row, meta)}
        if source := row.get("source_link") or row.get("source"):
            result["run_source"] = source
        for key in ("shots", "notes"):
            if row.get(key) not in (None, ""):
                result[key] = row[key]
        if row.get("model_release_date"):
            result["model_released"] = _day(row["model_release_date"])
        if row.get("self_reported") not in (None, ""):
            result["self_reported"] = str(row["self_reported"]).lower() == "true"
        scores.append(result)
    pick = min if scores and scores[0]["direction"] == "lower_is_better" else max
    return {"scores": scores, "models": len(models), "top": pick(scores, key=lambda r: r["score"], default=None)}


def _board_context(meta: dict) -> str:
    fields = ("description", "metric_description", "scoring", "methodology", "evaluation_protocol", "tool_policy")
    return "\n".join(dict.fromkeys(str(meta[k]).strip() for k in fields if meta.get(k)))[:1600]


def _board_page(url: str) -> dict:
    """Keep the evaluation instructions separate from tables of model results."""
    from bp.judge.packets import mark_selections
    from bp.judge.release_material import Article

    article = Article()
    article.feed(mark_selections(common.fetch_text(url, timeout=12, tries=2)))
    article.close()
    article.flush()
    relevant = re.compile(r"\b(score[sd]?|scoring|accuracy|solved|correct|pass@\d+|attempts?|"
                          r"tools?|protocol|questions?|tasks?|test set|evaluat\w*|splits?|grading|"
                          r"answers?|metrics?|harness|agents?|subsets?)\b", re.I)
    prose = (s for i, s in enumerate(article.blocks, 1)
             if i not in article.table_blocks and ("[selected]" in s or len(s) > 30 and relevant.search(s)))
    return {"text": "\n".join(dict.fromkeys(prose))[:3200]}


def add_board_context(entries: list[dict], limit: int = 32) -> None:
    """Share the board's own method across runs. Limit network fetches, not cache hits."""
    from bp.judge.packets import Cache

    cache = Cache(RADAR / "board-context")
    boards = {}
    for entry in entries:
        url = entry.get("url") or ""
        base = BOARD_PAGES.get(entry["source"])
        if not base or not url.startswith(base) or url == base:
            continue
        if entry.get("context_url") or all(row.get("protocol") for row in entry.get("scores", [])):
            continue
        boards.setdefault(url, []).append(entry)

    for url, group in sorted(boards.items(), key=lambda item: -len(item[1][0]["scores"])):
        page = cache.get(url)
        if limit and not cache.fresh(url, 30):
            page = cache.load(url, lambda: _board_page(url), 30, [])
            limit -= 1
        if not page or not page.get("text"):
            continue
        for entry in group:
            context = entry.get("context") or entry.get("description") or ""
            entry["context"] = "\n".join(dict.fromkeys((context + "\n" + page["text"]).strip().splitlines()))
            entry["context_url"] = url


def release_dates(text: str | None) -> dict[str, str]:
    """`source:id` -> release day, from catalog/benchmark_dates.yml."""
    if not text:
        return {}
    try:
        table = (parse_yaml(text) or {}).get("benchmarks") or {}
    except YamlError as err:
        warn(f"  radar: benchmark_dates.yml not read ({err})")
        return {}
    return {key: str(v["released"])[:10] for key, v in table.items() if isinstance(v, dict) and v.get("released")}


def board_entries(snap: dict, bench_rows: list[dict], score_rows: list[dict], dates: dict[str, str]) -> list[dict]:
    """One entry per benchmark of one crawl, in the shape docs/design.md gives."""
    source = snap["source"]
    cols = {"score": "benchmark_score", "model": "model_name", "organization": "organization_name",
            **(snap.get("columns") or {})}
    bcols = snap.get("benchmark_columns") or {}
    grouped = {}
    for raw in score_rows:
        row = {**raw, **{key: raw[col] for key, col in cols.items() if col in raw}}
        grouped.setdefault(row.get("benchmark_id"), []).append(row)
    out = []
    for raw in bench_rows:
        bench = {**raw, **{key: raw[col] for key, col in bcols.items() if col in raw}}
        bid = bench.get("benchmark_id") or ""
        full = bench.get("benchmark_name") or bench.get("name") or bid
        # The Saturation study's names carry the paper title: "GPQA: A Graduate-Level ...".
        name = re.split(r":\s", full, maxsplit=1)[0].strip() if source == "Benchmark Saturation" else full
        url = BENCH_URL[source].format(id=bid) if source in BENCH_URL else \
            (bench.get("detail_source_url") or snap.get("source_url") or "")
        entry = {"name": name, "source": source, "source_id": bid, "snapshot": snap["id"], "url": url,
                 "released": (bench.get("released") or dates.get(f"{DATE_PREFIX.get(source, '')}:{bid}") or None),
                 **board_scores(grouped.get(bid, []), bench)}
        for key in ("description", "metric"):
            if bench.get(key):
                entry[key] = bench[key][:600]
        context = _board_context(bench)
        if context and context != entry.get("description"):
            entry["context"] = context
        if name != full:
            entry["description"] = full[:600]
        if bench.get("categories"):
            try:
                entry["categories"] = json.loads(bench["categories"])
            except ValueError:
                pass
        out.append(entry)
    return out


def collect_boards(manifest_text: str, dates: dict[str, str], previous: dict | None) -> tuple[list, list, dict]:
    """Download every file the manifest lists; return (snapshots, benchmark entries, counters)."""
    manifest = parse_yaml(manifest_text)
    snaps, entries = [], []
    stat = {"snapshots": 0, "files": 0, "with_scores": 0, "catalog_only": 0, "failed": []}
    old_by_snap: dict[str, list] = {}
    for e in (previous or {}).get("benchmarks") or []:
        old_by_snap.setdefault(e.get("snapshot") or "", []).append(e)
    for snap in manifest.get("snapshots") or []:
        sid = snap["id"]
        stat["snapshots"] += 1
        info = {"id": sid, "source": snap["source"], "crawled": str(snap.get("crawled_at") or "")[:10],
                "url": snap.get("source_url"), "benchmarks": snap.get("benchmark_count"),
                "score_rows": snap.get("score_row_count") if snap.get("scores_file") else None}
        try:
            bench_path = get_board_file(snap["benchmark_file"], snap.get("benchmark_sha256"))
            stat["files"] += 1
            bench_rows = read_csv(bench_path)
            if snap.get("benchmark_count") is not None and len(bench_rows) != snap["benchmark_count"]:
                raise ValueError(f"{bench_path.name}: {len(bench_rows)} rows, manifest says {snap['benchmark_count']}")
            if not snap.get("scores_file"):
                # A registry without scores (OpenCompass Hub, Claire Radar): kept on disk and listed,
                # but its rows are not "tracked by a leaderboard".
                stat["catalog_only"] += 1
                say(f"  {sid}: {len(bench_rows)} catalog rows, no scores file (downloaded, not listed as leaderboards)")
                snaps.append(info)
                continue
            score_path = get_board_file(snap["scores_file"], snap.get("scores_sha256"))
            stat["files"] += 1
            score_rows = read_csv(score_path)
            if snap.get("score_row_count") is not None and len(score_rows) != snap["score_row_count"]:
                raise ValueError(f"{score_path.name}: {len(score_rows)} rows, manifest says {snap['score_row_count']}")
            found = board_entries(snap, bench_rows, score_rows, dates)
            live = {e["source_id"]: e for e in old_by_snap.get(sid, []) if e.get("retrieved")}
            for entry in found:
                if newer := live.get(entry["source_id"]):
                    for key in ("top", "models", "scores", "retrieved"):
                        entry[key] = newer[key]
            entries += found
            stat["with_scores"] += 1
            say(f"  {sid}: {len(found)} benchmarks, {sum(len(e['scores']) for e in found)} scores")
        except Exception as err:  # noqa: BLE001  one bad crawl is reported; the others still count
            note = str(err)[:160]
            stat["failed"].append(f"{sid}: {note}")
            warn(f"  {sid}: FAILED {note}")
            kept = old_by_snap.get(sid) or []
            entries += kept                       # an earlier good answer stays
            info["note"] = f"not refreshed: {note}"
        snaps.append(info)
    return snaps, entries, stat


# ------------------------------------------------------------------ Epoch AI
# Not Radar, but the same kind of fact (an aggregator tracks this benchmark, best score so far),
# and the first version kept it in the same table. Epoch AI Benchmarking Hub, CC BY 4.0.

def epoch_entries(zip_bytes: bytes, pages: dict[str, dict] | None = None) -> list[dict]:
    z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    names = {Path(n).name: n for n in z.namelist()}
    meta = list(csv.DictReader(io.TextIOWrapper(z.open(names["benchmark_metadata.csv"]), "utf-8")))
    out = []
    for m in meta:
        page = (pages or {}).get(m["benchmark"]) or {}
        entry = {"name": m["benchmark"], "source": "Epoch AI", "source_id": m.get("source_file") or m["benchmark"],
                 "snapshot": "epoch", "url": page.get("url") or "https://epoch.ai/benchmarks",
                 "released": m.get("release_date") or None}
        if page.get("description"):
            entry["description"] = page["description"][:600]
        context = _board_context(m)
        if context:
            entry["context"] = (entry.get("description", "") + "\n" + context).strip()
        if page.get("links"):
            entry["links"] = page["links"]
        ceiling = number(m.get("score_ceiling"))
        if ceiling is not None and ceiling != 1.0:
            entry["ceiling"] = round(ceiling * 100, 1)      # best score Epoch thinks is reachable, percent
        if m.get("superseded_by"):
            entry["superseded_by"] = m["superseded_by"]
        f, col = m.get("source_file"), m.get("score_column")
        rows = []
        if f and f in names:
            for r in csv.DictReader(io.TextIOWrapper(z.open(names[f]), "utf-8")):
                row = {k.lower().replace(" ", "_"): v for k, v in r.items() if k}
                row["score"] = r.get(col)
                row["model"] = row.get("name") or row.get("model_version") or row.get("model")
                row["model_release_date"] = row.get("model_release_date") or row.get("release_date")
                row["score_date"] = row.get("score_date") or row.get("evaluation_date") or row.get("date")
                rows.append(row)
        entry.update(board_scores(rows, {**m, "metric": m.get("metric") or col}))
        out.append(entry)
    return out


def collect_epoch(previous: dict | None) -> tuple[dict | None, list[dict], str | None]:
    """(snapshot line, entries, failure). On failure the entries from the last run are kept."""
    old = [e for e in (previous or {}).get("benchmarks") or [] if e.get("source") == "Epoch AI"]
    old_snap = next((s for s in (previous or {}).get("snapshots") or [] if s.get("id") == "epoch"), None)
    how = "fresh"
    try:
        try:
            had = EPOCH_ZIP.exists() and EPOCH_ZIP.stat().st_size > 0
            before = EPOCH_ZIP.stat().st_mtime if had else None
            body = common.cached(EPOCH_ZIP, EPOCH_URL, max_age_days=1.0, timeout=120)
            if had and EPOCH_ZIP.stat().st_mtime == before:
                how = "cached"
        except FetchError as err:
            if not EPOCH_ZIP.exists():
                raise
            warn(f"  epoch: download failed ({err.status or err.note}); using the copy on disk")
            body, how = EPOCH_ZIP.read_bytes(), "stale"
        legacy = common.read_json(common.DATA / "epoch.json", {}) or {}    # first version's page cache: urls, links
        pages = {b["name"]: b["page"] for b in legacy.get("benchmarks") or [] if b.get("page")}
        found = epoch_entries(body, pages)
    except Exception as err:  # noqa: BLE001
        note = str(err)[:160]
        warn(f"  epoch: FAILED {note}")
        return old_snap, old, note
    day = dt.datetime.fromtimestamp(EPOCH_ZIP.stat().st_mtime, dt.timezone.utc).date().isoformat()
    say(f"  epoch ({how}): {len(found)} benchmarks, {sum(1 for e in found if e['top'])} with a top score")
    snap = {"id": "epoch", "source": "Epoch AI", "crawled": day, "url": "https://epoch.ai/benchmarks",
            "benchmarks": len(found), "score_rows": sum(len(e["scores"]) for e in found)}
    return snap, found, None


# ------------------------------------------------------------------ model cards

def build_model_cards(cards_text: str, scores_text: str | None) -> dict:
    """model_cards.yml (+ benchmark_scores.yml) -> the shape docs/design.md gives.

    `cards` lists only frontier model cards, system cards, technical reports and release posts.
    Radar's `source_documents` (a benchmark's own leaderboard or paper) are not cards; they are
    only used to give a score its URL.
    """
    reg = parse_yaml(cards_text)
    docs = {d["id"]: d for d in (reg.get("source_documents") or []) + (reg.get("model_cards") or [])}
    card_ids = {d["id"] for d in reg.get("model_cards") or []}
    known = {b["id"] for b in reg.get("benchmarks") or []}
    cards: dict[str, list] = {}
    for card in reg.get("model_cards") or []:
        for bid in card.get("benchmarks") or []:
            if bid not in known:
                continue
            cards.setdefault(bid, []).append({
                "model": card.get("model"), "vendor": card.get("organization"), "published": _day(card.get("published")),
                "url": card.get("url"), "kind": card.get("document_type")})
    metric: dict[str, dict] = {}
    scores: dict[str, list] = {}
    if scores_text:
        sc = parse_yaml(scores_text)
        metric = {b["benchmark_id"]: b for b in sc.get("benchmarks") or []}
        for r in sc.get("results") or []:
            bid = r.get("benchmark_id")
            meta = metric.get(bid) or {}
            unit = r.get("unit") or meta.get("unit")
            doc = docs.get(r.get("source_id")) or {}
            scale = number(r.get("scale") or meta.get("scale"))
            row = {"model": r.get("model"), "org": r.get("organization"), "score": number(r.get("value")),
                   "scale": scale if scale is not None else {"percent": 100, "fraction": 1}.get(unit),
                   "unit": unit, "direction": r.get("direction") or meta.get("direction"),
                   "date": _day(r.get("score_date") or r.get("reported_at") or doc.get("published")),
                   "url": doc.get("url"), "document_type": doc.get("document_type"),
                   "from_card": r.get("source_id") in card_ids,
                   **_context(r, meta)}
            if row["direction"] == "lower_is_better":
                row["lower_is_better"] = True             # an error rate: a low score is not headroom
            if r.get("reported_by"):
                row["reported_by"] = r["reported_by"]     # a third party repeating someone else's figure
            scores.setdefault(bid, []).append(row)
    out = []
    for b in reg.get("benchmarks") or []:
        bid = b["id"]
        m = metric.get(bid) or {}
        entry = {"name": b.get("name") or bid, "radar_id": bid, "released": _day(b.get("released")),
                 "aliases": b.get("aliases") or [], "domain": b.get("domain"), "url": b.get("url"),
                 "cards": sorted(cards.get(bid, []), key=lambda c: (c["published"] or "", c["model"] or "")),
                 "scores": sorted(scores.get(bid, []), key=lambda s: (s["date"] or "", s["model"] or ""))}
        if m:
            entry["metric"] = {"name": m.get("metric"), "unit": m.get("unit"), "direction": m.get("direction")}
        out.append(entry)
    out.sort(key=lambda e: e["radar_id"])
    return {"as_of": common.today().isoformat(), "source": "Benchmark Radar (CC BY-NC-SA 4.0)",
            "cards_total": len(reg.get("model_cards") or []), "benchmarks": out}


# ------------------------------------------------------------------ main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state-dir", type=Path, default=common.STATE)
    ap.add_argument("--days", type=int, help="snapshots: only the last N days")
    ap.add_argument("--no-snapshots", action="store_true", help="skip the daily snapshots")
    ap.add_argument("--no-epoch", action="store_true", help="leave Epoch AI out of leaderboards.json")
    ap.add_argument("--refresh", action="store_true", help="fetch the yml files again even when a day old or less")
    ap.add_argument("--strict", action="store_true", help="require every requested feed")
    args = ap.parse_args(argv)
    age = 0.0 if args.refresh else 1.0
    result: dict = {"attempted": 0, "ok": 0, "failed": 0, "failures": []}

    def done(name: str, ok: bool, note: str = "") -> None:
        result["attempted"] += 1
        result["ok" if ok else "failed"] += 1
        if not ok:
            result["failures"].append(f"{name}: {note}"[:200])

    # 1. daily snapshots
    if not args.no_snapshots:
        snap = collect_snapshots(args.days)
        result["snapshots"] = {**snap, "failed": len(snap["failed"])}
        done("snapshots", not snap["failed"] and snap["on_disk"] > 0, "; ".join(snap["failed"][:3]) or "none on disk")

    texts = {key: load_yml(name, age) for key, name in YML.items()}
    result["yml"] = {YML[key]: how for key, (_, how) in texts.items()}

    # 2 + 4. leaderboard crawls
    board_path = args.state_dir / "leaderboards.json"
    previous = common.read_json(board_path)
    manifest_text = texts["manifest"][0]
    snaps, entries, failed_boards = None, [], None
    if manifest_text:
        try:
            snaps, entries, stat = collect_boards(manifest_text, release_dates(texts["dates"][0]), previous)
            result["leaderboards"] = {**stat, "failed": len(stat["failed"])}
            done("leaderboard crawls", not stat["failed"], "; ".join(stat["failed"][:3]))
        except Exception as err:  # noqa: BLE001  a manifest we cannot read: keep the old state file
            failed_boards = f"manifest not read: {str(err)[:140]}"
    else:
        failed_boards = "leaderboard_snapshots.yml not available"
    if failed_boards:
        warn(f"  leaderboards: FAILED {failed_boards}")
        done("leaderboard crawls", False, failed_boards)
        snaps = [s for s in (previous or {}).get("snapshots") or [] if s.get("id") != "epoch"]
        entries = [e for e in (previous or {}).get("benchmarks") or [] if e.get("source") != "Epoch AI"]
    if not args.no_epoch:
        esnap, eentries, efail = collect_epoch(previous)
        done("epoch", efail is None, efail or "")
        if esnap:
            snaps.append(esnap)
        entries += eentries
    if entries:
        add_board_context(entries)
        entries.sort(key=lambda e: (e["source"], common.norm(e["name"]), str(e.get("source_id"))))
        common.write_json(board_path, {"as_of": common.today().isoformat(), "snapshots": snaps, "benchmarks": entries})
        by_source: dict[str, int] = {}
        for e in entries:
            by_source[e["source"]] = by_source.get(e["source"], 0) + 1
        result.setdefault("leaderboards", {})["entries"] = by_source
        say(f"  leaderboards.json: {len(entries)} entries ({', '.join(f'{k} {v}' for k, v in sorted(by_source.items()))})")
    else:
        warn("  leaderboards.json: nothing to write; left as it was")

    # 3. model cards and document scores
    cards_text, scores_text = texts["cards"][0], texts["scores"][0]
    if cards_text:
        try:
            try:
                table = build_model_cards(cards_text, scores_text)
                scores_note = None if scores_text else "benchmark_scores.yml not available"
            except YamlError as err:
                if not scores_text:
                    raise
                table = build_model_cards(cards_text, None)      # cards alone are still worth having
                scores_note = f"benchmark_scores.yml not read: {str(err)[:120]}"
            benches = table["benchmarks"]
            if not benches:
                raise ValueError("no benchmarks in model_cards.yml")
            if scores_note:                                       # keep the scores we had
                old = {b["radar_id"]: b for b in (common.read_json(args.state_dir / "model_cards.json") or {}).get("benchmarks") or []}
                for b in benches:
                    b["scores"] = (old.get(b["radar_id"]) or {}).get("scores") or []
            common.write_json(args.state_dir / "model_cards.json", table)
            result["model_cards"] = {"benchmarks": len(benches), "cards": table["cards_total"],
                                     "on_a_card": sum(1 for b in benches if b["cards"]),
                                     "with_scores": sum(1 for b in benches if b["scores"]),
                                     "score_rows": sum(len(b["scores"]) for b in benches)}
            say(f"  model_cards.json: {len(benches)} benchmarks, {table['cards_total']} cards, "
                f"{result['model_cards']['on_a_card']} named on a card, {result['model_cards']['score_rows']} score rows")
            done("model cards", True)
            done("document scores", scores_note is None, scores_note or "")
        except Exception as err:  # noqa: BLE001  keep the old state file
            warn(f"  model cards: FAILED {str(err)[:160]}")
            done("model cards", False, str(err)[:160])
    else:
        done("model cards", False, "model_cards.yml not available")

    say("RESULT " + json.dumps(result, ensure_ascii=False))
    return int(not result["ok"] or (args.strict and result["failed"] > 0))


if __name__ == "__main__":
    raise SystemExit(main())
