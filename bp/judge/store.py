"""Shared by both backends: stamping a validated answer and merging rows into the state file."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from bp import common
from bp.judge import records, schema
from bp.judge.queue import STATE_FILE

GOOD = {"screen": schema.is_good_screen, "profile": schema.is_good_profile}
_lock = threading.Lock()


def stamp(task: str, clean: dict, backend: str, model: str | None, version: str, packet: dict,
          *, problems=None) -> dict:
    """A validated answer as a state row. `id`, `input` and `read` come from the packet, never from the model."""
    by = {"backend": backend, "model": model, "prompt": version}
    if task == "screen":
        return {**clean, "input": packet["input"], "judged_by": by, "judged_at": common.today().isoformat()}
    body = {k: v for k, v in clean.items() if k != "id"}
    if problems is None:
        problems = []
    # Bind each result to a single source actually read, never a model-supplied URL.
    sections = [(kind, url, schema.Text(packet["text"][start:end], literal=True))
                for kind, url, start, end in packet.get("sections", []) if kind != "files"]
    for result in [body.get("edition"), body.get("best_reported"), *body.get("other_results", [])]:
        if result:
            urls = {url for kind, url, text in sections
                    if kind == result.get("source") and text.has(result["quote"])}
            result["url"] = next(iter(urls)) if len(urls) == 1 else None
            if not result["url"]:
                label = "edition" if result is body.get("edition") else f"score {result['score']}"
                problems.append(f"{label}: citation matched {len(urls)} documents of the stated kind")
    if body.get("edition") and not body["edition"]["url"]:
        del body["edition"]
    if packet.get("family"):
        body["proposed_parent"] = packet["family"]
        if (body.get("relationship") == "unrelated"
                and not (body.get("identity_note") and body.get("evidence", {}).get("identity"))):
            body["relationship"] = "uncertain"
            problems.append("unrelated: missing identity evidence or reason, set to uncertain")
        if body.get("edition") and (body.get("relationship") != "related"
                                    or common.norm(body["edition"]["name"]) != common.norm(packet["name"])):
            del body["edition"]
            problems.append("edition removed: unconfirmed relationship or title mismatch")
        body.setdefault("edition", None)
    return {"id": packet["id"], "judged_at": common.today().isoformat(), "judged_by": by,
            "input": packet["input"], "read": packet["read"], **body}


def profile(state, packet, answer, backend, model, version, instructions, *, request_id=None):
    clean, problems = schema.validate_profile(answer, packet["text"], packet["id"], sections=packet["sections"])
    row = None
    if clean:
        row = stamp("profile", clean, backend, model, version, packet, problems=problems)
        if instructions:
            row["criteria"] = common.digest(instructions)
        if row["include"] == "yes":
            records.save_sources(state, packet)
    records.record(state, "profile-checks", benchmark=packet["id"], source_input=packet["input"], request_id=request_id,
                   answer=answer, problems=problems, validated=row)
    return row, problems


def lost_source(previous: dict | None, read: dict) -> str | None:
    """A lost source deserves a retry, even if the remaining text supports an answer."""
    if not previous or not schema.is_good_profile(previous):
        return None
    before = previous.get("read") or {}
    for kind in ("paper", "readme"):
        if before.get(kind) and not read.get(kind):
            # Removed source links must not pin a profile to a misidentified project.
            if kind == "readme" and "pages" in read and not read.get("repo_requested"):
                continue
            return kind
    return next((url for url in read.get("missing", []) if url in before.get("pages", [])), None)


def merge(task: str, state_dir: Path, rows: list[dict]) -> dict:
    """Add rows to the task's state file. A row without a usable answer never replaces one that has it."""
    if not rows:
        return {"written": 0, "kept_old": 0}
    path = Path(state_dir) / STATE_FILE[task]
    with _lock:
        have = common.by_id(common.read_jsonl(path))
        kept = 0
        for row in rows:
            old = have.get(row["id"])
            if task == "profile" and (lost := lost_source(old, row.get("read") or {})):
                row = dict(row, include="unreadable", note=f"Missing previous source: {lost}")
            new = common.keep_good(old, row, GOOD[task])
            kept += new is not row
            if new is row:
                new = {k: v for k, v in row.items() if k != "note"}
            elif task == "profile":
                new["last_attempt"].update({k: row[k] for k in ("input", "source_urls") if k in row})
            have[row["id"]] = new
        common.write_jsonl(path, list(have.values()))
    return {"written": len(rows) - kept, "kept_old": kept}


def answer_text(reply):
    return re.sub(r"(?is)<think>.*?(?:</think>|\Z)", "", reply).strip() if isinstance(reply, str) else ""


def parse_json(reply: str, want: type):
    """The JSON object or array in a model's reply, ignoring code fences and words around it."""
    reply = answer_text(reply)
    reply = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply)
    try:
        value = json.loads(reply)
    except ValueError:
        opener, closer = ("[", "]") if want is list else ("{", "}")
        start, end = reply.find(opener), reply.rfind(closer)
        if start < 0 or end <= start:
            raise ValueError(f"no JSON {'array' if want is list else 'object'} in the reply") from None
        value = json.loads(reply[start:end + 1])
    if want is list and isinstance(value, dict):
        value = value.get("results") if isinstance(value.get("results"), list) else [value]
    if want is dict and isinstance(value, list) and len(value) == 1:
        value = value[0]
    if not isinstance(value, want):
        raise ValueError(f"the reply is not a JSON {'array' if want is list else 'object'}")
    return value
