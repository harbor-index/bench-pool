"""Review research value from cited material. Preview the queue unless --apply is set."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bp import common
from bp.judge import api, queue, records, series, store
from bp.judge.reader import Reader

SYSTEM = (queue.PROMPTS / "research.md").read_text()
DAILY_LIMIT = 32
LEVELS = {1: "low", 2: "medium", 3: "high", 4: "critical", None: None}


def material(bench, profile, best=None):
    scope = records.target(bench, profile)
    if scope.get("edition"):
        scope["edition"] = {"name": scope["edition"]["name"]}
    return {"scope": scope, "input": profile.get("input"),
            "grading": (profile.get("release") or {}).get("verifier_note"), "best": best}


def target_for(bench, st):
    bid = bench["id"]
    target = material(bench, st["profiles"][bid], st.get("best_results", {}).get(bid))
    if question := st.get("score_questions", {}).get(bid):
        target["unconfirmed"] = question
    return target


def fingerprint(target):
    return records.request_id(SYSTEM, target)


def current(st, bench):
    review = st.get("reviews", {}).get(bench["id"])
    if review and series.eligible(bench, st) and review.get("fingerprint") == fingerprint(target_for(bench, st)):
        return review


def level(review):
    return LEVELS[review.get("stars")] if review else None


def citations(items, sources):
    if not isinstance(items, dict) or not items:
        raise ValueError("cite the source passages")
    return {role: records.citation(sources, refs) for role, refs in items.items()}


def validate(answer, target, sources):
    stars = answer.get("stars")
    if "stars" not in answer or (stars is not None and type(stars) is not int) or stars not in LEVELS:
        raise ValueError("expected one to four stars or null")
    note, gap = answer.get("note"), answer.get("gap")
    if not isinstance(note, str) or not note.strip() or (gap is not None and not isinstance(gap, str)):
        raise ValueError("explain the priority in words")
    if stars is None and not (gap or "").strip():
        raise ValueError("identify the missing evidence")
    cited = citations(answer.get("evidence"), sources)
    return {"stars": stars, "note": note.strip(), "gap": gap.strip() if gap else None,
            "evidence": cited, "fingerprint": fingerprint(target), "model": api.model_name(), "checked": common.now()}


def pending(st, ids=None):
    order = {i: n for n, i in enumerate(ids or ())}
    waiting = st.get("pending_scores", set())
    items = [b for b in st["benchmarks"]
             if b["id"] not in waiting and (ids is None or b["id"] in order)
             and series.eligible(b, st) and not current(st, b)]
    items.extend(job for job, saved in series.comparisons(st, order if ids is not None else None)
                 if saved is None and waiting.isdisjoint(job["members"]))

    def position(item):
        members = item.get("members") or [item["id"]]
        ready = max(st["profiles"][bid].get("judged_at", "") for bid in members)
        return order.get(item["id"], len(order)), ready, "members" in item, item["id"]

    return sorted(items, key=position)


def compare(job, reader):
    bid = job["id"]
    key = job["fingerprint"]

    def parse(reply):
        return series.validate(store.parse_json(reply, dict), job["members"])

    editions = reader.ask(f"series {bid}", job["message"], parse, system=series.SYSTEM, stage="series",
                          benchmark=bid, request_id=key)
    result = {"id": bid, "fingerprint": key, "editions": editions, "model": api.model_name(), "checked": common.now()}
    records.record(reader.state, "series-checks", benchmark=bid, request_id=key, validated=result)
    return result


def assess(bench, st, reader):
    try:
        return compare(bench, reader) if "members" in bench else rate(bench, st, reader)
    except api.Unavailable:
        return None
    except (api.CallError, ValueError) as err:
        if not reader.defer(bench, err):
            common.warn(f"verify {bench['id']}: {err}")
        return None


def rate(bench, st, reader):
    bid = bench["id"]
    target = target_for(bench, st)
    originals = records.sources(reader.state, target["input"], bench)
    if not originals:
        common.warn(f"verify {bid}: source packet unavailable for this profile")
        records.record(reader.state, "verify-checks", benchmark=bid, source_input=target["input"],
                       error="source packet unavailable")
        return None
    sources = records.passages(originals, exclude=target["scope"].get("other_sources", ()))
    read = st["profiles"][bid]["read"]
    request = {"as_of": common.today().isoformat(), "target": target["scope"], "sources": sources,
               "grading": target["grading"], "best": target["best"],
               "limits": {key: read[key] for key in ("cut", "missing") if read.get(key)}}
    if "unconfirmed" in target:
        request["unconfirmed"] = target["unconfirmed"]

    def parse(reply):
        return validate(store.parse_json(reply, dict), target, sources)

    message = json.dumps(request, ensure_ascii=False)
    request_id = records.request_id(SYSTEM, message)
    result = reader.ask(f"verify {bid}", message, parse, benchmark=bid,
                        source_input=target["input"], request_id=request_id)
    records.record(reader.state, "verify-checks", benchmark=bid, source_input=target["input"],
                   request_id=request_id, validated=result, priority=level(result))
    return {"id": bid, **result}


def main(argv=None):
    from bp import priority

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--ids-file", type=Path)
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--limit", type=int, default=DAILY_LIMIT)
    size.add_argument("--all", action="store_true", help="include every pending rating and comparison in scope")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--backfill", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    st = priority.load(args.state_dir)
    today = common.today()
    priority.prepare_scores(st, priority.mentions(st, today), today)
    due = pending(st, queue.read_ids(None, args.ids_file) if args.ids_file else None)
    selected = due if args.all else due[:args.limit]
    if not args.apply:
        for b in selected:
            common.say(f"{b['id']} {b['name']}")
        common.say(f"{len(due)} pending, {len(selected)} selected")
        return 0
    reader = Reader("verify", SYSTEM, state=args.state_dir, backfill=args.backfill)
    if selected:
        by_id = queue.source_index(args.state_dir, st)
        selected = [b if "members" in b else by_id.get(b["id"], b) for b in selected]
    attempted = ok = 0
    with ThreadPoolExecutor(args.workers) as pool:
        for items in reader.passes(selected):
            for start in range(0, len(items), 32):
                group = items[start:start + 32]
                if not reader.retrying:
                    attempted += len(group)
                changed = set()
                for row in pool.map(lambda b: assess(b, st, reader), group):
                    if row:
                        key = "series" if "editions" in row else "reviews"
                        st[key][row["id"]] = row
                        changed.add(key)
                        ok += 1
                for key in changed:
                    filename = "series.jsonl" if key == "series" else "verification.jsonl"
                    common.write_jsonl(args.state_dir / filename, list(st[key].values()))
                reader.progress(ok, len(due))
                if reader.stopped.is_set():
                    break
    stats = {"queued": len(due), "attempted": attempted, "ok": ok, "failed": attempted - ok,
             "remaining": len(due) - ok}
    common.say("RESULT " + json.dumps(stats))
    return 3 if reader.stopped.is_set() else int(bool(stats["failed"]))


if __name__ == "__main__":
    raise SystemExit(main())
