"""Review research value from cited material. Preview the queue unless --apply is set."""

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common
from bp.judge import api, queue, records, store
from bp.judge.reader import Reader

SYSTEM = (queue.PROMPTS / "research.md").read_text()
DAILY_LIMIT = 32
LEVELS = {1: "low", 2: "medium", 3: "high", 4: "critical", None: None}


def evidence(profile):
    items = {k: {"quote": profile["quotes"][k], "urls": urls}
             for k, urls in profile.get("evidence", {}).items() if urls}
    edition = profile.get("edition")
    if edition and edition.get("url"):
        items["edition"] = {"quote": edition["quote"], "urls": [edition["url"]]}
    return items


def material(bench, profile):
    return {"id": bench["id"], "name": bench["name"], "input": profile.get("input"),
            "scope": records.target(bench, profile), "evidence": evidence(profile)}


def target_for(bench, st):
    bid = bench["id"]
    profile = st["profiles"][bid]
    target = material(bench, profile)
    target["grading"] = (profile.get("release") or {}).get("verifier_note")
    target["best"] = st.get("best_results", {}).get(bid)
    return target


def reference_for(bench, st):
    """Revisit an assessment when the release named in the source becomes readable."""
    from bp.priority import match_edition

    label = (st["profiles"][bench["id"]].get("edition") or {}).get("compared_to")
    if not label:
        return None
    root = bench.get("parent") or bench["id"]
    family = [b for b in st["benchmarks"] if b["id"] != bench["id"]
              and (b.get("parent") or b["id"]) == root]
    match = match_edition(label, st["by_id"][root]["name"], [b["name"] for b in family])
    for b in family:
        if b["name"] == match and eligible(b, st):
            return material(b, st["profiles"][b["id"]])


def fingerprint(target, peer=None, reference=None):
    sources = [target.get("scope"), target.get("input"), target.get("grading"), target.get("best"), peer]
    if reference and reference != peer:
        sources.append(reference)
    return common.digest(SYSTEM, json.dumps(sources, sort_keys=True))


def current(st, bench):
    review = st.get("reviews", {}).get(bench["id"])
    if not review or not eligible(bench, st):
        return None
    peer = review.get("peer")
    if peer:
        other = st["by_id"].get(peer["id"])
        if not other or not eligible(other, st):
            return None
        peer = material(other, st["profiles"][other["id"]])
    target = target_for(bench, st)
    if review.get("fingerprint") == fingerprint(target, peer, reference_for(bench, st)):
        return review


def level(review):
    return LEVELS[review.get("stars")] if review else None


def citations(items, sources):
    if not isinstance(items, dict) or not items:
        raise ValueError("cite the source passages")
    return {role: records.citation(sources, refs) for role, refs in items.items()}


def validate(answer, target, peers, sources, reference=None):
    stars = answer.get("stars")
    if "stars" not in answer or (stars is not None and type(stars) is not int) or stars not in LEVELS:
        raise ValueError("expected one to four stars or null")
    note, gap = answer.get("note"), answer.get("gap")
    if not isinstance(note, str) or not note.strip() or (gap is not None and not isinstance(gap, str)):
        raise ValueError("explain the priority in words")
    if stars is None and not (gap or "").strip():
        raise ValueError("identify the missing evidence")
    cited = citations(answer.get("evidence"), sources)
    peer = comparison = None
    if answer.get("peer_id") is not None:
        peer = next((p for p in peers if p["id"] == answer["peer_id"]), None)
        if not peer:
            raise ValueError("cite a supplied peer")
        key = answer.get("peer_evidence")
        if not isinstance(key, str) or key not in peer["evidence"]:
            raise ValueError("cite the peer evidence for the difference")
        comparison = {"id": peer["id"], "name": peer["name"], "evidence": {key: peer["evidence"][key]}}
    return {"stars": stars, "note": note.strip(), "gap": gap.strip() if gap else None,
            "evidence": cited, "peer": comparison,
            "fingerprint": fingerprint(target, peer, reference), "model": api.model_name(), "checked": common.now()}


def eligible(bench, st):
    profile = st["profiles"].get(bench["id"], {})
    return (queue.reviewed(profile) and bool(profile.get("input"))
            and (not bench.get("parent") or bool(profile.get("edition"))))


def pending(st, ids=None):
    order = {i: n for n, i in enumerate(ids or ())}
    items = [b for b in st["benchmarks"]
             if (ids is None or b["id"] in order) and eligible(b, st) and not current(st, b)]
    return sorted(items, key=lambda b: (order.get(b["id"], 0), st["profiles"][b["id"]].get("judged_at", ""), b["id"]))


def peers_for(bench, st, reference=None):
    """Retrieve close comparisons. The reader decides whether any is relevant."""
    def terms(b):
        return set(re.findall(r"[a-z]{4,}", f"{b['name']} {b.get('summary') or ''}".lower()))

    target = terms(bench)
    ranked = []
    for b in st["benchmarks"]:
        if b["id"] == bench["id"]:
            continue
        same_family = (bench.get("parent") or bench["id"]) == (b.get("parent") or b["id"])
        same_topic = (b.get("area") == bench.get("area") and b.get("sub") and b["sub"] == bench.get("sub"))
        if not (same_family or same_topic) or not eligible(b, st):
            continue
        if not evidence(st["profiles"][b["id"]]):
            continue
        other = terms(b)
        if same_family or len(target & other) >= 2:
            named = bool(reference and reference["id"] == b["id"])
            ranked.append((named, same_family, len(target & other) / max(len(target | other), 1), b["name"], b["id"]))
    return [material(st["by_id"][i], st["profiles"][i]) for *_, i in sorted(ranked, reverse=True)[:3]]


def assess(bench, st, reader):
    bid = bench["id"]
    target = target_for(bench, st)
    originals = records.sources(reader.state, target["input"], bench)
    if not originals:
        common.warn(f"verify {bid}: source packet unavailable for this profile")
        records.record(reader.state, "verify-checks", benchmark=bid, source_input=target["input"],
                       error="source packet unavailable")
        return None
    reference = reference_for(bench, st)
    peers = peers_for(bench, st, reference)
    excluded = target["scope"].get("other_sources", [])
    sources = records.passages({k: doc for k, doc in originals.items() if k not in excluded})
    read = st["profiles"][bid]["read"]
    request = {"target": target["scope"], "sources": sources, "peers": peers,
               "grading": target["grading"], "best": target["best"],
               "limits": {key: read[key] for key in ("cut", "missing") if read.get(key)}}

    def parse(reply):
        return validate(store.parse_json(reply, dict), target, peers, sources, reference)

    message = json.dumps(request, ensure_ascii=False)
    request_id = records.request_id(SYSTEM, message)
    try:
        result = reader.ask(f"verify {bid}", message, parse, benchmark=bid,
                            source_input=target["input"], request_id=request_id)
    except api.Unavailable:
        return None
    except (api.CallError, ValueError) as err:
        if not reader.defer(bench, err):
            common.warn(f"verify {bid}: {err}")
        return None
    records.record(reader.state, "verify-checks", benchmark=bid, source_input=target["input"],
                   request_id=request_id, validated=result, priority=level(result))
    return {"id": bid, **result}


def main(argv=None):
    from bp import priority

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--ids-file", type=Path)
    parser.add_argument("--limit", type=int, default=DAILY_LIMIT)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    st = priority.load(args.state_dir)
    today = common.today()
    priority.prepare_scores(st, priority.mentions(st, today), today)
    path = args.state_dir / "verification.jsonl"
    due = pending(st, queue.read_ids(None, args.ids_file) if args.ids_file else None)
    selected = due[:args.limit]
    if not args.apply:
        for b in selected:
            common.say(f"{b['id']} {b['name']}")
        common.say(f"{len(due)} pending, {len(selected)} selected")
        return 0
    reader = Reader("verify", SYSTEM, state=args.state_dir, backfill=args.backfill)
    if selected:
        by_id = queue.source_index(args.state_dir, st)
        selected = [by_id.get(b["id"], b) for b in selected]
    attempted = ok = 0
    with ThreadPoolExecutor(args.workers) as pool:
        for items in reader.passes(selected):
            for start in range(0, len(items), 32):
                group = items[start:start + 32]
                if not reader.retrying:
                    attempted += len(group)
                saved = [r for r in pool.map(lambda b: assess(b, st, reader), group) if r]
                if saved:
                    st["reviews"].update(common.by_id(saved))
                    common.write_jsonl(path, list(st["reviews"].values()))
                    ok += len(saved)
                reader.progress(ok, len(due))
                if reader.stopped.is_set():
                    break
    stats = {"queued": len(due), "attempted": attempted, "ok": ok, "failed": attempted - ok,
             "remaining": len(due) - ok}
    common.say("RESULT " + json.dumps(stats))
    return 3 if reader.stopped.is_set() else int(bool(stats["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
