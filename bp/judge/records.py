"""Private review inputs and decisions. These files never enter the site export."""

import gzip
import json
import os
import re
import textwrap
import threading
import unicodedata
from pathlib import Path

from bp import common
from bp.judge import packets

_lock = threading.Lock()


def directory(state):
    if root := os.environ.get("BP_REVIEW_DIR"):
        return Path(root) / state.name
    return (common.RAW if state.resolve() == common.STATE.resolve() else state) / "reviews"


def request_id(system, message):
    """Compare actual inputs, including comparison material and any report charts."""
    text = message if isinstance(message, str) else json.dumps(message, sort_keys=True)
    return common.digest(system, text)


def record(state, stage, **fields):
    """Append one complete event, including failed attempts, across parallel readers."""
    path = directory(state) / f"{stage}.jsonl.gz"
    line = json.dumps({"at": common.now(), **fields}, ensure_ascii=False) + "\n"
    event = gzip.compress(line.encode(), compresslevel=3)
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as stream:
            stream.write(event)


def target(bench, profile):
    """Use one evaluation boundary for measurement, research and their cache keys."""
    scope = {"id": bench["id"], "name": bench["name"]}
    for field in ("evaluation", "tasks_count", "collection_count"):
        if profile.get(field) is not None:
            scope[field] = profile[field]
    if "populations" in profile:
        scope["populations"] = {key: {k: v for k, v in group.items() if k != "refs"}
                                for key, group in profile["populations"].items()}
    if profile.get("other_sources"):
        scope["other_sources"] = profile["other_sources"]
    if edition := profile.get("edition"):
        scope["edition"] = {k: edition[k] for k in ("name", "kind", "change", "compared_to",
                                                     "tasks", "environment", "grading") if k in edition}
    return scope


def documents(text, sections):
    """Keep the source IDs printed in the packet, including gaps for file listings."""
    return {f"s{i}": {"kind": kind, "url": url, "text": text[start:end]}
            for i, (kind, url, start, end) in enumerate(sections, 1) if kind != "files"}


def passages(docs, *, exclude=()):
    """Give each paragraph or table row an address within the original document."""
    numbered = {}
    for source, doc in docs.items():
        if source in exclude:
            continue
        lines = (part for line in doc["text"].splitlines() if line.strip()
                 for part in textwrap.wrap(line, width=640, break_long_words=False, break_on_hyphens=False,
                                           replace_whitespace=False, expand_tabs=False))
        numbered[source] = {"kind": doc["kind"], "url": doc["url"],
                            "passages": {f"{source}.{n}": text for n, text in enumerate(lines, 1)}}
    return numbered


_NUMBER = re.compile(r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?|\.\d+)(?:%|[kKmMbBtT]\b)?")


def mark_numbers(lines, values):
    """Leave each line intact. Give each printed number an address in this request."""
    marked = {}
    for ref, text in lines.items():
        plain = unicodedata.normalize("NFKC", text).replace("−", "-")
        plain = re.sub(r"<(?:th|td)\b[^>]*>", " ", plain)
        plain = re.sub(r"(?<=\d)\s+(?=%)", "", plain)
        labels = []
        for token in _NUMBER.findall(plain):
            if token[-1].isalpha():  # A magnitude abbreviation is not an exact numeric cell.
                continue
            key = f"n{len(values) + 1}"
            values[key] = (ref, token.replace(",", ""))
            labels.append(f"{key}={token}")
        marked[ref] = text + ("  [" + " ".join(labels) + "]" if labels else "")
    return marked


def numbered(sources):
    values = {}
    annotated = {key: dict(doc, passages=mark_numbers(doc["passages"], values))
                 for key, doc in sources.items()}
    return annotated, values


def selected(row, field, values):
    label = row.get(field)
    if isinstance(label, str):
        if label in values:
            return values[label]
        qualified = re.fullmatch(r"(.+)[.:](n\d+)", label)
        if qualified and qualified[2] in values and values[qualified[2]][0] == qualified[1]:
            return values[qualified[2]]
    raise ValueError(f"unknown {field}: {label}")


def count(row, field, values):
    ref, token = selected(row, field, values)
    if not token.isdecimal() or int(token) <= 0:
        raise ValueError(f"{field} must identify a positive integer")
    return ref, int(token)


def measurement(row, values, refs):
    """Only the selected number and total supply values, regardless of citation order."""
    ref, value = selected(row, "value_id", values)
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        raise ValueError("expected supporting passage IDs")
    cited = [*refs, ref]
    total = None
    if row.get("total_id") is not None:
        other, total = count(row, "total_id", values)
        cited.append(other)
    return ref, value, total, list(dict.fromkeys(cited))


def citation(sources, refs):
    """Resolve the cited IDs only. Text and links come from the stored inputs."""
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
        raise ValueError("expected a list of passage IDs")
    quotes, urls = [], []
    for ref in dict.fromkeys(refs):
        doc = sources.get(ref.partition(".")[0])
        if not doc or ref not in doc["passages"]:
            raise ValueError(f"unknown passage {ref}")
        quotes.append(doc["passages"][ref])
        if doc["url"] not in urls:
            urls.append(doc["url"])
    return {"refs": refs, "quote": " … ".join(quotes), "urls": urls}


def source_path(state, digest):
    return directory(state) / "sources" / (digest + ".json.gz")


def save_sources(state, packet):
    """Keep document boundaries from the exact reading, even if the URL later changes."""
    docs = documents(packet["text"], packet["sections"])
    path = source_path(state, packet["input"])
    with _lock:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            with gzip.open(temp, "wt", encoding="utf-8") as stream:
                json.dump(docs, stream, ensure_ascii=False)
            temp.replace(path)
    return docs


def sources(state, digest, bench=None):
    """Recover an evicted source packet only from the exact same cached input."""
    if not digest:
        return None
    path = source_path(state, digest)
    if path.is_file():
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    if bench:
        packet = packets.build(bench, packets.Cache(offline=True))
        if packet["input"] == digest and packets.has_material(packet):
            return save_sources(state, packet)
    return None
