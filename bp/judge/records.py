"""Private review inputs and decisions. These files never enter the site export."""

import gzip
import json
import os
import textwrap
import threading
from pathlib import Path

from bp import common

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


def documents(text, sections):
    """Keep the source IDs printed in the packet, including gaps for file listings."""
    return {f"s{i}": {"kind": kind, "url": url, "text": text[start:end]}
            for i, (kind, url, start, end) in enumerate(sections, 1) if kind != "files"}


def passages(docs):
    """Give each paragraph or table row an address within the original document."""
    numbered = {}
    for source, doc in docs.items():
        lines = (part for line in doc["text"].splitlines() if line.strip()
                 for part in textwrap.wrap(line, width=640, break_long_words=False, break_on_hyphens=False,
                                           replace_whitespace=False, expand_tabs=False))
        numbered[source] = {"kind": doc["kind"], "url": doc["url"],
                            "passages": {f"{source}.{n}": text for n, text in enumerate(lines, 1)}}
    return numbered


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


def save_sources(state, packet):
    """Keep document boundaries from the exact reading, even if the URL later changes."""
    docs = documents(packet["text"], packet["sections"])
    path = directory(state) / "sources" / (packet["input"] + ".json.gz")
    with _lock:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            with gzip.open(temp, "wt", encoding="utf-8") as stream:
                json.dump(docs, stream, ensure_ascii=False)
            temp.replace(path)
    return docs


def sources(state, digest):
    if not digest:
        return None
    path = directory(state) / "sources" / (digest + ".json.gz")
    if not path.is_file():
        return None
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)
