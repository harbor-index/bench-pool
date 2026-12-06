"""Shared by both backends: stamping a validated answer and merging rows into the state file."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from bp import common
from bp.judge import schema
from bp.judge.queue import STATE_FILE

GOOD = {"screen": schema.is_good_screen, "profile": schema.is_good_profile}
_lock = threading.Lock()


def stamp(task: str, clean: dict, backend: str, model: str | None, version: str, packet: dict | None = None) -> dict:
    """A validated answer as a state row. `id`, `input` and `read` come from the packet, never from the model."""
    by = {"backend": backend, "model": model, "prompt": version}
    if task == "screen":
        return {**clean, "judged_by": by, "judged_at": common.today().isoformat()}
    body = {k: v for k, v in clean.items() if k != "id"}
    return {"id": packet["id"], "judged_at": common.today().isoformat(), "judged_by": by,
            "input": packet["input"], "read": packet["read"], **body}


def merge(task: str, state_dir: Path, rows: list[dict]) -> dict:
    """Add rows to the task's state file. A row without a usable answer never replaces one that has it."""
    if not rows:
        return {"written": 0, "kept_old": 0}
    path = Path(state_dir) / STATE_FILE[task]
    with _lock:
        have = common.by_id(common.read_jsonl(path))
        kept = 0
        for row in rows:
            new = common.keep_good(have.get(row["id"]), row, GOOD[task])
            kept += new is not row
            if new is row:
                new = {k: v for k, v in row.items() if k != "note"}
            have[row["id"]] = new
        common.write_jsonl(path, list(have.values()))
    return {"written": len(rows) - kept, "kept_old": kept}


def parse_json(reply: str, want: type):
    """The JSON object or array in a model's reply, ignoring code fences and words around it."""
    reply = re.sub(r"(?s)<think>.*?</think>", "", reply or "").strip()
    reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply)
    try:
        value = json.loads(reply)
    except ValueError:
        opener, closer = ("[", "]") if want is list else ("{", "}")
        start, end = reply.find(opener), reply.rfind(closer)
        if start < 0 or end <= start:
            raise ValueError(f"no JSON {'array' if want is list else 'object'} in the reply: {reply[:120]!r}") from None
        value = json.loads(reply[start:end + 1])
    if want is list and isinstance(value, dict):
        value = value.get("results") if isinstance(value.get("results"), list) else [value]
    if want is dict and isinstance(value, list) and len(value) == 1:
        value = value[0]
    if not isinstance(value, want):
        raise ValueError(f"the reply is not a JSON {'array' if want is list else 'object'}")
    return value


def screen_record(candidate: dict) -> dict:
    """What the screen is shown for one candidate."""
    return {"id": candidate["rid"], "title": candidate.get("title") or "",
            "source": ", ".join((candidate.get("sources") or [])[:3]), "origin": candidate.get("origin") or "",
            "text": (candidate.get("summary") or "")[:1500],
            "links": [l.get("url") for l in (candidate.get("links") or [])[:4] if l.get("url")]}
