"""Compare sampling decisions on a private copy of a prepared review state."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common, priority
from bp.judge import api, queue, records, series, store, verify
from bp.judge.reader import Reader

HERE = Path(__file__).resolve().parent
RESEARCH = (HERE / "research.md").read_text()
INTRINSIC = (HERE / "intrinsic.md").read_text()
CRITIC = (HERE / "critic.md").read_text()
SYSTEMS = {"A": RESEARCH, "B": INTRINSIC + "\n" + RESEARCH, "C": CRITIC + "\n" + RESEARCH}


def activate(arm, *, persist=False):
    """Both the current reader and a fresh priority process must hash the same prompt."""
    system = SYSTEMS[arm]
    if persist:
        if HERE.parent != common.ROOT:
            raise ValueError("install as scripts/methods.py in the private checkout")
        (queue.PROMPTS / "research.md").write_text(system)
    verify.SYSTEM = system
    return system


def intrinsic_request(profile, sources, limits):
    """Only the profile's task descriptions. A cited paragraph may also contain results."""
    release = profile.get("release") or {}
    descriptions = {"problem": profile.get("problem"), "design": profile.get("design"),
                    "origin": release.get("origin_note"), "verifier": release.get("verifier_note")}
    sketch = {}
    for field, text in descriptions.items():
        refs = profile.get("refs", {}).get(field, [])
        if text and all(ref in sources.get(ref.partition(".")[0], {}).get("passages", {}) for ref in refs):
            sketch[field] = {"text": text, "refs": refs}
    return {"task_sketch": sketch, "limits": {k: True for k in limits}}


def validate_work(answer, sketch, sources):
    note, fields = answer.get("note"), answer.get("facts")
    if not isinstance(note, str) or not note.strip():
        raise ValueError("explain the work in words")
    if (not isinstance(fields, list) or (sketch and not fields)
            or any(not isinstance(key, str) or key not in sketch for key in fields)):
        raise ValueError("identify the supplied task facts used")
    refs = {k: sketch[k]["refs"] for k in fields if sketch[k]["refs"]}
    return {"note": note.strip(), "facts": fields, "evidence": verify.citations(refs, sources) if refs else {},
            "model": api.model_name(), "checked": common.now()}


def ask(reader, stage, system, target, request, validate):
    message = json.dumps(request, ensure_ascii=False)
    bid = target["scope"]["id"]
    tags = {"benchmark": bid, "source_input": target["input"], "request_id": records.request_id(system, message)}

    def parse(reply):
        return validate(store.parse_json(reply, dict))

    result = reader.ask(f"{stage} {bid}", message, parse, stage=stage, system=system, **tags)
    if "stars" in result:
        tags["priority"] = verify.level(result)
    records.record(reader.state, stage + "-checks", **tags, validated=result)
    return result


def rate(arm, bench, st, reader):
    bid = bench["id"]
    target = verify.target_for(bench, st)
    originals = records.sources(reader.state, target["input"])
    if not originals:
        records.record(reader.state, "verify-checks", benchmark=bid, source_input=target["input"],
                       error="source packet unavailable")
        raise ValueError("source packet unavailable")
    if arm == "A":
        return verify.rate(bench, st, reader)

    # Keep the final evidence packet identical to verify.rate, including scope exclusions.
    profile = st["profiles"][bid]
    sources = records.passages(originals, exclude=target["scope"].get("other_sources", ()))
    limits = {k: profile["read"][k] for k in ("cut", "missing") if profile["read"].get(k)}
    request = {"as_of": common.today().isoformat(), "target": target["scope"], "sources": sources,
               "grading": target["grading"], "best": target["best"], "limits": limits}
    if "unconfirmed" in target:
        request["unconfirmed"] = target["unconfirmed"]

    def decision(answer):
        return verify.validate(answer, target, sources)

    if arm == "B":
        sketch = intrinsic_request(profile, sources, limits)
        first = ask(reader, "intrinsic", INTRINSIC, target, sketch,
                    lambda answer: validate_work(answer, sketch["task_sketch"], sources))
        key = "work_note"
    else:
        def draft(answer):
            return dict(decision(answer), fingerprint=records.request_id(RESEARCH, target))

        first = ask(reader, "draft", RESEARCH, target, request, draft)
        key = "draft"

    # Preserve the full first judgment privately. The second reader sees no vote.
    request[key] = {"note": first["note"], "evidence": {k: v["refs"] for k, v in first["evidence"].items()}}
    result = ask(reader, "verify", verify.SYSTEM, target, request, decision)
    return {"id": bid, **result}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=SYSTEMS)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--ids", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args(argv)
    ids = queue.read_ids(None, args.ids)
    if not ids or args.workers < 1:
        parser.error("supply a nonempty list of IDs and at least one worker")
    st = priority.load(args.state)
    invalid = [i for i in ids if i not in st["by_id"] or not series.eligible(st["by_id"][i], st)]
    if invalid:
        parser.error("unknown or ineligible IDs: " + ", ".join(invalid))
    today = common.today()
    priority.prepare_scores(st, priority.mentions(st, today), today)
    activate(args.arm, persist=True)
    due = [st["by_id"][i] for i in ids if not verify.current(st, st["by_id"][i])]
    reader = Reader("verify", verify.SYSTEM, state=args.state)

    def assess(bench):
        try:
            return rate(args.arm, bench, st, reader)
        except api.Unavailable:
            return None
        except (api.CallError, ValueError) as err:
            common.warn(f"verify {bench['id']}: {err}")
            return None

    ok = attempted = 0
    with ThreadPoolExecutor(args.workers) as pool:
        for start in range(0, len(due), args.workers):
            group = due[start:start + args.workers]
            attempted += len(group)
            for row in pool.map(assess, group):
                if row:
                    st["reviews"][row["id"]] = row
                    ok += 1
            common.write_jsonl(args.state / "verification.jsonl", list(st["reviews"].values()))
            reader.progress(ok, len(due))
            if reader.stopped.is_set():
                break
    stats = {"queued": len(due), "attempted": attempted, "ok": ok,
             "failed": attempted - ok, "remaining": len(due) - ok}
    common.say("RESULT " + json.dumps(stats))
    return 3 if reader.stopped.is_set() else int(bool(stats["remaining"]))


if __name__ == "__main__":
    raise SystemExit(main())
