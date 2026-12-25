"""Review research value from cited material. Preview the queue unless --apply is set."""

import argparse
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common
from bp.judge import api, packets, queue, records, schema, store
from bp.judge.reader import Reader

SYSTEM = (queue.PROMPTS / "research.md").read_text()
DAILY_LIMIT = 32
PREVIEW_CHARS = 24_000
OPTIONS = {
    "value": ("consequential", "useful", "limited", "uncertain"),
    "measurement": ("supported", "mixed", "broken", "unknown"),
    "contribution": ("comparison", "diagnostic", "coverage", "unknown"),
}


def evidence(profile):
    items = {k: {"quote": profile["quotes"][k], "urls": urls}
             for k, urls in profile.get("evidence", {}).items() if urls}
    edition = profile.get("edition")
    if edition and edition.get("url"):
        items["edition"] = {"quote": edition["quote"], "urls": [edition["url"]]}
    return items


def material(bench, profile):
    return {"id": bench["id"], "name": bench["name"], "input": profile.get("input"),
            "evidence": evidence(profile)}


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
    # The target is read from its documents. Only peer quotes enter the request.
    sources = [{k: target.get(k) for k in ("id", "name", "input")}, peer]
    if reference and reference != peer:
        sources.append(reference)
    return common.digest(SYSTEM, str(PREVIEW_CHARS), json.dumps(sources, sort_keys=True))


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
    target = material(bench, st["profiles"][bench["id"]])
    if review.get("fingerprint") == fingerprint(target, peer, reference_for(bench, st)):
        return review


def level(review):
    """Only documented limitations lower priority. Missing evidence leaves a question open."""
    if not review:
        return None
    value, measurement = review["value"], review["measurement"]
    if value == "limited" or measurement == "broken":
        return "low"
    if value == "uncertain" or measurement == "unknown":
        return None
    if measurement == "mixed":
        return "medium"
    if value == "consequential" and review["contribution"] in ("diagnostic", "comparison"):
        return "critical"
    return "high"


def citations(items, sources):
    """Check only attribution and literal text. Each passage belongs to one document."""
    if not isinstance(items, list) or not items:
        raise ValueError("cite the source passages")
    evidence = {}
    counts = Counter()
    texts = {}
    for item in items:
        if not isinstance(item, dict) or item.get("role") not in ("design", "verifier", "diagnostic", "limitation"):
            raise ValueError("invalid citation role")
        role, quote = item["role"], item.get("quote")
        ref = item.get("source")
        if not isinstance(ref, str) or ref not in sources:
            raise ValueError(f"{role}: unknown cited source")
        if ref not in texts:
            texts[ref] = schema.Text(sources[ref]["text"], literal=True)
        if not texts[ref].has(quote):
            raise ValueError(f"{role}: quote missing from the cited source")
        counts[role] += 1
        key = role if counts[role] == 1 else f"{role} {counts[role]}"
        evidence[key] = {"quote": quote.strip(), "urls": [sources[ref]["url"]]}
    return evidence


def validate(answer, target, peers, sources, reference=None):
    for key, choices in OPTIONS.items():
        if answer.get(key) not in choices:
            raise ValueError(f"missing or invalid {key}")
    cited = citations(answer.get("evidence"), sources)
    if (answer["value"] != "uncertain" or answer["contribution"] == "comparison") and "design" not in cited:
        raise ValueError("cite the task or design that establishes value")
    adverse = answer["value"] == "limited" or answer["measurement"] in ("mixed", "broken")
    if adverse and "limitation" not in cited:
        raise ValueError("cite the documented limitation")
    impact = answer.get("impact")
    if adverse and not (isinstance(impact, str) and impact.strip()):
        raise ValueError("explain the limitation's effect on the current evaluation")
    if answer["measurement"] != "unknown" and "verifier" not in cited:
        raise ValueError("measurement needs grading evidence")
    if answer["contribution"] == "diagnostic" and "diagnostic" not in cited:
        raise ValueError("diagnostic needs supporting evidence")
    peer = next((p for p in peers if p["id"] == answer.get("peer_id")), None)
    diff = answer.get("difference")
    comparison = answer["contribution"] == "comparison"
    peer_key = answer.get("peer_evidence")
    if comparison:
        if not peer or not isinstance(diff, str) or not diff.strip():
            raise ValueError("comparison needs a supplied peer and a concrete difference")
        if not isinstance(peer_key, str) or peer_key not in peer["evidence"]:
            raise ValueError("cite the peer evidence for the difference")
    note = answer.get("note")
    gap = answer.get("gap")
    if not isinstance(note, str) or not note.strip() or (gap is not None and not isinstance(gap, str)):
        raise ValueError("explain the decision in words")
    if (answer["value"] == "uncertain" or answer["measurement"] == "unknown") and not (gap or "").strip():
        raise ValueError("identify the missing evidence")
    peer = peer if comparison else None
    return {**{k: answer[k] for k in OPTIONS}, "evidence": cited,
            "peer": {"id": peer["id"], "name": peer["name"],
                     "evidence": {peer_key: peer["evidence"][peer_key]}} if peer else None,
            "difference": diff.strip() if peer else None, "impact": impact.strip() if adverse else None,
            "note": note.strip(), "gap": gap.strip() if gap else None,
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
    target = material(bench, st["profiles"][bid])
    originals = records.sources(reader.state, target["input"])
    if not originals:
        packet = packets.build(bench, packets.Cache(offline=True))
        if packet["input"] != target["input"] or not packets.has_material(packet):
            common.warn(f"verify {bid}: source packet unavailable for this profile")
            records.record(reader.state, "verify-checks", benchmark=bid, source_input=target["input"],
                           error="source packet unavailable")
            return None
        originals = records.save_sources(reader.state, packet)
    reference = reference_for(bench, st)
    peers = peers_for(bench, st, reference)
    sources = {key: dict(doc, text=packets.paper_excerpt(doc["text"], PREVIEW_CHARS),
                         abridged=len(doc["text"]) > PREVIEW_CHARS) for key, doc in originals.items()}
    read = st["profiles"][bid]["read"]
    request = {"target": {"id": bid, "name": bench["name"]}, "sources": sources, "peers": peers,
               "limits": {key: read[key] for key in ("cut", "missing") if read.get(key)}}

    def parse(reply):
        answer = store.parse_json(reply, dict)
        if "reread" in answer:
            key, question = answer["reread"], answer.get("question")
            if "question" in request or not isinstance(key, str) or not sources.get(key, {}).get("abridged"):
                raise ValueError("only one abridged source can be expanded once")
            if not isinstance(question, str) or not question.strip():
                raise ValueError("specify the fact to check")
            return {"reread": key, "question": question.strip()}
        return validate(answer, target, peers, sources, reference)

    follow_up = bench.get("reread_request")
    steps = ("reread",) if follow_up else ("verify", "reread")
    try:
        for step in steps:
            if follow_up:
                key = follow_up["reread"]
                sources[key] = dict(originals[key], abridged=False)
                request.update(follow_up)
            message = json.dumps(request, ensure_ascii=False, sort_keys=True)
            request_id = records.request_id(SYSTEM, message)
            result = reader.ask(f"{step} {bid}", message, parse, benchmark=bid,
                                source_input=target["input"], request_id=request_id)
            if "reread" not in result:
                records.record(reader.state, "verify-checks", benchmark=bid, source_input=target["input"],
                               request_id=request_id, validated=result, priority=level(result))
                return {"id": bid, **result}
            follow_up = result
    except api.Unavailable:
        return None
    except (api.CallError, ValueError) as err:
        if not reader.defer(dict(bench, reread_request=follow_up), err):
            common.warn(f"verify {bid}: {err}")
        return None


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
        targets = queue.targets(st["benchmarks"], queue.hub_sources(args.state_dir, st["benchmarks"]),
                                priority.mentions(st), st["direct"])
        by_id = common.by_id(targets)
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
