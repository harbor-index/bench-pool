"""Private review inputs and decisions. These files never enter the site export."""

import gzip
import json
import os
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
