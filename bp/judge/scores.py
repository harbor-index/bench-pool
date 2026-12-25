"""Review publication and external measurements against the target benchmark. Preview unless --apply is set."""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from string import ascii_uppercase

from bp import common
from bp.collect import boards
from bp.judge import api, queue, records, schema, store
from bp.judge.reader import Reader

SYSTEM = (queue.PROMPTS / "results.md").read_text()
CRITERIA_ID = common.digest(SYSTEM)
BATCH = 16


def comparison(bench, profile):
    """All context used to decide whether a reported result measures this evaluation."""
    release = profile.get("release") or {}
    target = {"id": bench["id"], "name": bench["name"], "mode": bench.get("mode"),
              "design": profile.get("design"), "tasks_count": profile.get("tasks_count"),
              "subsets": release.get("subsets"), "verifier": (profile.get("quotes") or {}).get("verifier"),
              "grading": release.get("verifier"), "unit_evidence": (profile.get("quotes") or {}).get("tasks_count")}
    if edition := profile.get("edition"):
        target["edition"] = {k: edition.get(k) for k in ("name", "kind", "change")}
    return target


def groups(st, mentions, *, reports_only=False):
    """Bind each decision to its own source row and evaluation, independent of other rows."""
    for bid, info in mentions.items():
        profile = st["profiles"].get(bid)
        if not queue.reviewed(profile):
            continue
        bench = st["by_id"][bid]
        if bench.get("parent") and not profile.get("edition"):
            continue
        evaluation = comparison(bench, profile)
        if info.get("editions"):
            evaluation["editions"] = dict(sorted(info["editions"].items()))
        context = common.digest(CRITERIA_ID, json.dumps(evaluation, sort_keys=True))
        if not reports_only and "refs" in profile and profile.get("input"):
            key = common.digest(context, "sources", profile["input"])
            yield evaluation, {key: {"documents": profile["input"]}}
        rows = {}
        for row in info["scores"]:
            if reports_only and (row.get("source") != "release report" or "block" not in row):
                continue
            if row.get("via") or not row.get("url") or not row.get("model") or row.get("score") is None:
                continue
            evidence = json.dumps(row, sort_keys=True)
            rows[common.digest(context, evidence)] = row
        if rows:
            yield evaluation, rows


def apply_reviews(st, mentions):
    checked = {entry["url"]: page.get("success") for page in st.get("direct", {}).get("pages", {}).values()
               for entry in page.get("data", []) if isinstance(entry, dict)}
    publications = []
    for target, rows in groups(st, mentions):
        for key, row in rows.items():
            review = st.get("score_reviews", {}).get(key)
            if review and "documents" in row:
                publications.append((target["id"], key, review["fields"]["results"]))
            elif review:
                row.update(review["fields"], review_id=key)
            if date := checked.get(row.get("context_url")):
                row["observed"] = date
    for bid, key, results in publications:
        mentions[bid]["scores"].extend(dict(r, review_id=key) for r in results)


def decision(row, answer):
    """Preserve the reader's classifications. Scale is arithmetic on explicit units."""
    if not isinstance(answer.get("reason"), str) or not answer["reason"].strip():
        raise ValueError("missing reason")
    if not isinstance(answer.get("primary"), bool):
        raise ValueError("expected boolean primary")
    for field, choices in schema.RESULT_FIELDS.items():
        if answer.get(field) not in choices:
            raise ValueError(f"missing or invalid {field}")
    fields = {k: answer[k] for k in (*schema.RESULT_FIELDS, "primary")}
    for k in ("metric", "version", "agent", "protocol", "reason", "edition_id"):
        if isinstance(answer.get(k), str) and answer[k].strip():
            fields[k] = answer[k].strip()
    if "lower_is_better" in row:
        fields["lower_is_better"] = fields["direction"] == "lower_is_better"
    unit = fields["unit"]
    if row.get("unit") and row["unit"] != unit:
        fields["raw_unit"] = row["unit"]
    n = answer.get("denominator")
    if n is not None and (type(n) is not int or n <= 0):
        raise ValueError("invalid denominator")
    fields["denominator"] = n
    fields["scale"] = {"percent": 100, "fraction": 1, "count": n}.get(unit)
    return fields


def publication(answer, sources):
    """Attach the original passages, including the row the number came from."""
    refs = answer.get("refs")
    cited = records.citation(sources, refs)
    doc = sources[refs[0].split(".")[0]]
    score = answer.get("score")
    if type(score) not in (float, int) or score not in schema.score_numbers(doc["passages"][refs[0]]):
        raise ValueError("score absent from cited passages")
    fields = decision({}, answer)
    if fields["unit"] == "count" and fields["denominator"] is not None:
        if fields["denominator"] not in schema.score_numbers(cited["quote"]):
            raise ValueError("total absent from cited passages")
    return {**fields, **cited, "model": answer.get("model"), "score": score, "source": doc["kind"], "url": doc["url"]}


def batches(st, mentions, today, *, reports_only=False):
    direct = {entry.get("context_url") or entry["url"] for entry in boards.entries(st.get("direct", {}))}
    reviews = st["score_reviews"]

    for target, rows in groups(st, mentions, reports_only=reports_only):
        pending = [(key, row) for key, row in rows.items()
                   if key not in reviews and (row.get("date") or "") <= today.isoformat()]
        pending.sort(key=lambda pair: pair[1].get("date") or "", reverse=True)
        # One row per direct board per round, newest first within each round.
        counts, turns = Counter(), {}
        for key, row in pending:
            url = row.get("context_url")
            if url in direct:
                turns[key] = counts[url]
                counts[url] += 1
        pending.sort(key=lambda pair: turns.get(pair[0], len(rows)))
        for start in range(0, len(pending), BATCH):
            yield target, dict(pending[start:start + BATCH])


def pending_batches(st, mentions, today, *, reports_only=False):
    """Take one batch per benchmark before starting another, including undated direct results."""
    pending = []
    positions = {}
    for target, rows in batches(st, mentions, today, reports_only=reports_only):
        bid = target["id"]
        pos = positions.get(bid, 0)
        positions[bid] = pos + 1
        latest = max(row.get("date") or "" for row in rows.values())
        direct = any(row.get("board") in ("Artificial Analysis", "Harbor Hub") for row in rows.values())
        pending.append((pos, direct, latest, target, rows))
    pending.sort(key=lambda p: p[2], reverse=True)
    pending.sort(key=lambda p: (p[0], not p[1]))
    return [(target, rows) for _, _, _, target, rows in pending]


def review(batch, reader):
    target, rows = batch
    bid = target["id"]
    first = next(iter(rows))
    digest = rows[first].get("documents")
    keys = dict(zip(ascii_uppercase, rows))
    payload = {"target": target}
    if digest:
        originals = records.sources(reader.state, digest)
        if not originals:
            records.record(reader.state, "score-checks", benchmark=bid, source_input=digest, error="sources unavailable")
            common.warn(f"{bid}: saved documents unavailable")
            return {}
        payload["sources"] = records.passages(originals)
    else:
        payload["rows"] = [dict(rows[key], id=ref) for ref, key in keys.items()]

    def parse(reply):
        answers = store.parse_json(reply, list)
        if not all(isinstance(a, dict) for a in answers):
            raise ValueError("expected a list of decisions")
        if digest:
            return {first: {"results": [publication(a, payload["sources"]) for a in answers]}}
        return answers

    label = f"{bid}/{first}"
    message = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    request_id = records.request_id(SYSTEM, message)
    tags = {"benchmark": bid, "request_id": request_id, "source_input": digest, "rows": len(rows)}
    try:
        answers = reader.ask(label, message, parse, **tags)
    except api.Unavailable:
        return {}
    except (api.CallError, ValueError) as err:
        common.warn(f"{label}: {err}")
        reader.defer(batch, err)
        return {}
    if digest:
        records.record(reader.state, "score-checks", **tags, validated=answers[first])
        return answers

    by_id = {ref: [] for ref in keys}
    for answer in answers:
        ids = answer.get("ids")
        if isinstance(ids, list):
            for ref in ids:
                if isinstance(ref, str) and ref in keys:
                    by_id[ref].append(answer)
                else:
                    common.warn(f"{label}: unknown ID {ref}")

    accepted, missing, checks = {}, {}, {}
    for ref, key in keys.items():
        matches = by_id[ref]
        problems = []
        try:
            if len(matches) != 1:
                raise ValueError("duplicate ID" if matches else "missing answer")
            accepted[key] = decision(rows[key], matches[0])
        except ValueError as err:
            problems.append(str(err))
            common.warn(f"{bid}/{key} ({ref}): {err}")
            missing[key] = rows[key]
        checks[ref] = {"id": key, "problems": problems, "validated": accepted.get(key)}
    if reader.state is not None:
        records.record(reader.state, "score-checks", benchmark=bid, request_id=request_id, rows=checks)
    if missing:
        reader.defer((target, missing))
    return accepted


def main(argv=None):
    from bp import priority

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--limit", type=int, default=10, help="maximum batches to review")
    size.add_argument("--all", action="store_true", help="review every pending batch")
    parser.add_argument("--backfill", action="store_true", help="retry only missing rows at the end")
    parser.add_argument("--reports-only", action="store_true", help="only review scores extracted by the report reader")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--ids-file", type=Path, help="restrict review to these benchmarks")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    st = priority.load(args.state_dir)
    today = common.today()
    reviews = st["score_reviews"]

    ids = set(queue.read_ids(None, args.ids_file)) if args.ids_file else None

    def queue_batches():
        mentions = priority.mentions(st, today)
        if ids is not None:
            mentions = {k: v for k, v in mentions.items() if k in ids}
        return pending_batches(st, mentions, today, reports_only=args.reports_only)

    pending = queue_batches()
    queued = sum(len(rows) for _, rows in pending)
    common.say(f"{len(pending)} batches pending, {queued} results")
    if not args.apply:
        return 0
    reader = Reader("scores", SYSTEM, state=args.state_dir, backfill=args.backfill)
    model = api.model_name()
    limit = None if args.all else args.limit
    selected = pending[:limit]
    completed = set()
    attempted = 0

    def process(items, *, retry=False):
        nonlocal attempted
        routed = False
        for start in range(0, len(items), args.workers):
            group = items[start:start + args.workers]
            if not retry:
                attempted += len(group)
            jobs = {pool.submit(review, batch, reader): batch[0] for batch in group}
            changed = False
            for future in as_completed(jobs):
                evaluation = jobs[future]
                for key, fields in future.result().items():
                    if evaluation.get("editions") and fields.get("edition_id"):
                        routed = True
                    reviews[key] = {"id": key, "benchmark": evaluation["id"], "fields": fields,
                                    "criteria": CRITERIA_ID, "reader": model, "checked": today.isoformat()}
                    completed.add(key)
                    changed = True
            if changed:
                common.write_jsonl(args.state_dir / "score_reviews.jsonl", list(reviews.values()))
            reader.progress(len(completed), queued)
            if reader.stopped.is_set():
                break
        return routed

    with ThreadPoolExecutor(args.workers) as pool:
        for items in reader.passes(selected):
            routed = process(items, retry=reader.retrying)
            # A family reading can identify an edition. Only the original source goes to that edition.
            if routed and not reader.stopped.is_set():
                seen = {key for _, rows in pending for key in rows}
                for target, rows in queue_batches():
                    new = {key: row for key, row in rows.items() if key not in seen}
                    if new:
                        pending.append((target, new))
                        queued += len(new)
                extra = pending[len(selected):limit]
                if extra:
                    selected.extend(extra)
                    process(extra)
    total = sum(len(rows) for _, rows in selected)
    reviewed = len(completed)
    ok = sum(rows.keys() <= completed for _, rows in selected[:attempted])
    stats = dict(attempted=attempted, ok=ok, failed=attempted - ok, reviewed=reviewed, queued=queued, selected=total,
                 remaining=queued - reviewed, waiting=queued - total, incomplete=total - reviewed)
    if reader.stopped.is_set():
        stats["unavailable"] = True
    common.say("RESULT " + json.dumps(stats))
    return 3 if stats.get("unavailable") else int(bool(stats["incomplete"]))


if __name__ == "__main__":
    raise SystemExit(main())
