"""Review publication and external measurements against the target benchmark. Preview unless --apply is set."""

import argparse
import json
import re
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from string import ascii_uppercase

from bp import common
from bp.collect import boards
from bp.judge import api, queue, records, schema, store
from bp.judge.reader import Reader

COMMON = (queue.PROMPTS / "results.md").read_text()
SYSTEM = COMMON + "\n" + (queue.PROMPTS / "results-rows.md").read_text()
DOCUMENT_SYSTEM = COMMON + "\n" + (queue.PROMPTS / "results-documents.md").read_text()
SCOPE_SYSTEM = (queue.PROMPTS / "results-scope.md").read_text()
CRITERIA_ID = common.digest(SYSTEM)
DOCUMENT_CRITERIA_ID = common.digest(DOCUMENT_SYSTEM, SCOPE_SYSTEM)
BATCH = 16
RUN_FIELDS = {"model", "model_id", "org", "model_released", "score", "agent", "effort", "date"}


def comparison(bench, profile):
    """All context used to decide whether a reported result measures this evaluation."""
    release = profile.get("release") or {}
    quotes = profile.get("quotes") or {}
    return {**records.target(bench, profile), "mode": bench.get("mode"), "design": profile.get("design"),
            "subsets": release.get("subsets"), "grading": release.get("verifier"),
            "verifier": quotes.get("verifier"), "unit_evidence": quotes.get("tasks_count"),
            "scope_evidence": quotes.get("evaluation")}


def reader_row(row):
    """The original cell is for validation. The reader already sees the number and quote."""
    return {k: v for k, v in row.items() if k != "raw_value"}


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
        context = json.dumps(evaluation, sort_keys=True)
        if not reports_only and "refs" in profile and profile.get("input"):
            key = common.digest(DOCUMENT_CRITERIA_ID, context, profile["input"])
            yield evaluation, {key: {"documents": profile["input"]}}
            for source in st.get("score_sources", {}).get(bid, []):
                key = common.digest(DOCUMENT_CRITERIA_ID, context, source["input"])
                yield evaluation, {key: {"documents": source["input"], "supplement": source}}
        rows = {}
        for row in info["scores"]:
            if reports_only and (row.get("source") != "release report" or "block" not in row):
                continue
            if row.get("via") or not row.get("url") or not row.get("model") or row.get("score") is None:
                continue
            evidence = json.dumps(reader_row(row), sort_keys=True)
            rows[common.digest(CRITERIA_ID, context, evidence)] = row
        if rows:
            yield evaluation, rows


def apply_reviews(st, mentions, today=None):
    """Attach saved readings and identify evaluations still waiting for results."""
    through = (today or common.today()).isoformat()
    waiting = set()
    checked = {entry["url"]: page.get("success") for page in st.get("direct", {}).get("pages", {}).values()
               for entry in page.get("data", []) if isinstance(entry, dict)}
    publications = []
    for target, rows in groups(st, mentions):
        if editions := mentions[target["id"]].get("siblings"):
            target = dict(target, editions=editions)
        for key, row in rows.items():
            review = st.get("score_reviews", {}).get(key)
            if review and "documents" in row:
                publications.append((target, key, review["fields"]["results"]))
            elif review:
                row.update(respect_source(row, review["fields"], target), review_id=key)
            elif (row.get("date") or "") <= through:
                waiting.add(target["id"])
            if date := checked.get(row.get("context_url")):
                row["observed"] = date
    for target, key, results in publications:
        for result in results:
            fields = respect_source({}, result, target)
            mentions[target["id"]]["scores"].append(dict(fields, review_id=key))
    return waiting


def cited_version(row, version):
    """Bind the selected text to the cited record, never to the target or model name."""
    if not version:
        return "unknown"
    separator = r"[\s_\-‐‑–]+"
    literal = separator.join(map(re.escape, re.split(separator, version)))
    span = re.compile(r"(?<!\w)(?<!\d\.)" + literal + r"(?=$|\W|[⁰¹²³⁴⁵⁶⁷⁸⁹])(?!\.\d)", re.I)
    fields = ("label", "version", "instrument", "context", "quote", "protocol", "run_source", "notes")
    return version if any(span.search(row[k]) for k in fields if isinstance(row.get(k), str)) else "unknown"


def bind_edition(row, fields, target):
    """Only a unique release reference can route a result to another review."""
    from bp.priority import match_edition

    editions = target["editions"]
    family = target.get("name", "")
    refs = {fields.get("edition_id")}
    for version in (row.get("version"), fields.get("version")):
        refs.add(editions.get(match_edition(version, family, editions)))
    refs.discard(None)
    if len(refs) > 1:
        fields.pop("edition_id", None)
        fields.update(scope="unknown", conflict="edition")
    elif refs:
        ref, = refs
        own = target.get("id")
        if own not in editions.values():
            own = editions.get(match_edition((target.get("edition") or {}).get("name"), family, editions))
            fields["edition_id"] = ref
        if ref != own:
            fields["scope"] = "variant"


def respect_source(row, review, target):
    """Apply explicit source constraints to both new and saved readings."""
    fields = dict(review)
    direction = "lower_is_better" if row.get("lower_is_better") else row.get("direction")
    if direction in ("lower_is_better", "higher_is_better") and direction != fields.get("direction"):
        fields.update(direction=direction, conflict="direction")
    if row.get("lower_is_better"):
        fields["lower_is_better"] = True

    # A family reading can suggest a unit. Only a printed percent sign fixes it.
    unit = row.get("unit")
    raw = row.get("raw_value", fields.get("raw_value"))
    if raw is not None:
        unit = "percent" if raw.endswith("%") else None
        fields.pop("raw_unit", None)
    elif unit and unit != fields.get("unit"):
        fields["raw_unit"] = unit
    if unit in ("percent", "fraction", "count", "native") and unit != fields.get("unit"):
        fields.update(unit=unit, scale=row.get("scale"), conflict="unit")
    scale = row.get("scale")
    if scale is not None and fields.get("scale") is not None and fields["scale"] != scale:
        fields.update(unit=unit or "native", scale=scale, conflict="scale")
    if fields.get("conflict") and row.get("metric"):
        fields["metric"] = row["metric"]

    if row.get("scope") in ("subset", "variant", "unresolved_protocol"):
        fields["scope"] = row["scope"]
    if row.get("primary") is False:
        fields["primary"] = False
    if row.get("setting") == "nonstandard":
        fields["setting"] = "nonstandard"
    if target and target.get("editions") and fields.get("scope") in ("overall", "variant"):
        bind_edition(row, fields, target)
    return fields


def decision(row, answer, target=None):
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
    if row.get("agent"):
        fields["agent"] = row["agent"]
    if target:
        if row and (target.get("edition") or target.get("editions")):
            fields["version"] = cited_version(row, fields.get("version"))
            if fields["version"] == "unknown":
                fields.pop("edition_id", None)
        if "edition_id" in fields and fields["edition_id"] not in target.get("editions", {}).values():
            fields.pop("edition_id")
        population = answer.get("population")
        if isinstance(population, str) and population in target.get("populations", {}):
            fields["population"] = population
    unit = fields["unit"]
    n = row.get("denominator") if row.get("denominator") is not None else answer.get("denominator")
    if n is not None and (type(n) is not int or n <= 0):
        raise ValueError("invalid denominator")
    fields["denominator"] = n
    fields["scale"] = {"percent": 100, "fraction": 1, "count": n}.get(unit)
    return respect_source(row, fields, target) if row else fields


def publication(answer, sources, values, target=None):
    """Resolve the selected cells in the unchanged source, including their own citations."""
    ref, raw, total, refs = records.measurement(answer, values, answer.get("refs", []))
    cited = records.citation(sources, refs)
    doc = sources[ref.partition(".")[0]]
    fields = decision({}, dict(answer, denominator=total), target)
    result = {**fields, **cited, "model": answer.get("model"), "score": float(raw.removesuffix("%")),
              "raw_value": raw, "value_ref": ref, "source": doc["kind"], "url": doc["url"]}
    return respect_source({}, result, target)


def publications(answers, sources, values, payload, reader, label, tags):
    accepted, unresolved = [], []
    for i, row in enumerate(answers):
        try:
            if not isinstance(row, dict):
                raise ValueError("expected a result object")
            accepted.append(publication(row, sources, values, payload["target"]))
            continue
        except ValueError as err:
            issue = {"index": i, "problem": str(err), "answer": row}
        records.record(reader.state, "score-checks", **tags, rejected=issue)
        try:
            accepted.append(repair(issue, sources, values, payload, reader, label, tags))
        except ValueError as err:
            unresolved.append({"index": i, "problem": str(err)})
    resolve_scope(accepted, payload["target"], sources, reader, label, tags)
    return {"results": accepted, **({"unresolved": unresolved} if unresolved else {})}


def resolve_scope(results, target, sources, reader, label, tags):
    """Ask about conflicting claims before comparing success rates on one population."""
    metrics = {}
    for r in results:
        if r["primary"] and r["scope"] == "overall" and r["measure"] == "task_success":
            metrics.setdefault(r.get("population"), set()).add(r.get("metric"))
    disputed = {}
    for i, row in enumerate(results):
        if not row["primary"] or not (population := row.get("population")):
            continue
        mixed = row["scope"] == "overall" and row["measure"] == "task_success" and len(metrics[population]) > 1
        if mixed or (row["scope"] == "variant" and not row.get("edition_id")):
            disputed[str(i)] = row
    if not disputed:
        return
    rows = {k: {f: v for f, v in r.items() if f != "quote"} for k, r in disputed.items()}
    passages = {ref: sources[ref.split(".")[0]]["passages"][ref] for r in rows.values() for ref in r["refs"]}
    message = json.dumps({"target": target, "rows": rows, "passages": passages}, ensure_ascii=False)

    def parse(reply):
        answer = store.parse_json(reply, dict)
        if answer.keys() != rows.keys():
            raise ValueError("return a decision for each supplied ID")
        for item in answer.values():
            if (not isinstance(item, dict) or item.get("scope") not in schema.RESULT_FIELDS["scope"]
                    or item.get("measure") not in schema.RESULT_FIELDS["measure"]
                    or not isinstance(item.get("reason"), str) or not item["reason"].strip()):
                raise ValueError("expected scope, measure and reason")
        return answer

    result = reader.ask(label + "/scope", message, parse, system=SCOPE_SYSTEM,
                        **dict(tags, parent=tags["request_id"], request_id=records.request_id(SCOPE_SYSTEM, message)))
    for key, item in result.items():
        disputed[key].update({k: item[k] for k in ("scope", "measure", "reason")})


def repair(issue, sources, values, payload, reader, label, tags):
    """Revisit only this result and the passages it addressed, once."""
    row = issue["answer"]
    if not isinstance(row, dict):
        raise ValueError(issue["problem"])
    refs = row.get("refs")
    selected = {ref for ref in refs if isinstance(ref, str)} if isinstance(refs, list) else set()
    selected.update(ref for key, (ref, _) in values.items() if key in (row.get("value_id"), row.get("total_id")))
    lines = {ref: text for doc in payload["sources"].values()
             for ref, text in doc["passages"].items() if ref in selected}
    if not lines:
        raise ValueError(issue["problem"])
    available = {k: v for k, v in values.items() if v[0] in lines}
    message = json.dumps({"target": payload["target"], "repair": issue, "sources": lines}, ensure_ascii=False)
    details = dict(tags, parent=tags["request_id"], request_id=records.request_id(DOCUMENT_SYSTEM, message),
                   repair=issue["index"])

    def parse(reply):
        rows = store.parse_json(reply, list)
        if len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError("no single supported correction")
        result = publication(rows[0], sources, available, payload["target"])
        if not lines.keys() >= set(result["refs"]):
            raise ValueError("correction cites a passage outside the request")
        return result

    return reader.ask(f"{label}/repair-{issue['index']}", message, parse, retry=False, system=DOCUMENT_SYSTEM, **details)


def column(row):
    """Share only identical leaderboard evidence, including the metric and source URL."""
    if row.get("source") == "leaderboard":
        return {k: v for k, v in reader_row(row).items() if k not in RUN_FIELDS}


def shared_column(rows):
    if len(rows) > 1:
        header = column(next(iter(rows.values())))
        if header and all(column(row) == header for row in rows.values()):
            return header


def batches(st, mentions, today, *, reports_only=False):
    direct = {entry.get("context_url") or entry["url"] for entry in boards.entries(st.get("direct", {}))}
    reviews = st["score_reviews"]

    for target, rows in groups(st, mentions, reports_only=reports_only):
        units = {}
        for key, row in rows.items():
            if key in reviews or (row.get("date") or "") > today.isoformat():
                continue
            header = column(row)
            group = json.dumps(header, sort_keys=True) if header else key
            units.setdefault(group, {})[key] = row
        pending = sorted(units.values(), key=lambda unit: next(iter(unit.values())).get("date") or "", reverse=True)
        counts = Counter()

        def turn(unit):
            url = next(iter(unit.values())).get("context_url")
            if url in direct:
                counts[url] += 1
                return counts[url]
            return len(rows) + 1

        jobs, singles = [], {}
        for unit in sorted(pending, key=turn):
            if len(unit) > 1:
                jobs.append(dict(sorted(unit.items())))
                continue
            if not singles or len(singles) == BATCH:
                singles = {}
                jobs.append(singles)
            singles.update(unit)
        for batch in jobs:
            yield target, batch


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


def row_request(rows):
    if header := shared_column(rows):
        keys = {f"R{i}": key for i, key in enumerate(rows, 1)}
        fields = sorted({k for row in rows.values() for k in row if k in RUN_FIELDS})
        runs = [[ref, *(rows[key].get(k) for k in fields)] for ref, key in keys.items()]
        return keys, {"table": header, "columns": ["id", *fields], "rows": runs}
    keys = dict(zip(ascii_uppercase, rows))
    return keys, {"expected_ids": list(keys), "rows": [dict(reader_row(rows[k]), id=ref) for ref, k in keys.items()]}


def table_decisions(answers, keys, target, rows):
    """Apply one reading of the column and only the stated run-level exceptions."""
    if not answers or not isinstance(answers[0], dict) or answers[0].get("ids") != ["all"]:
        raise ValueError("missing column decision")
    shared, *exceptions = answers
    overrides = {}
    for item in exceptions:
        refs = item.get("ids") if isinstance(item, dict) else None
        if not isinstance(refs, list) or not refs:
            raise ValueError("missing exception IDs")
        changes = {k: v for k, v in item.items() if k != "ids"}
        for ref in refs:
            if not isinstance(ref, str) or ref not in keys or ref in overrides:
                raise ValueError(f"invalid or repeated exception {ref}")
            overrides[ref] = changes
    return {key: decision(rows[key], shared | overrides.get(ref, {}), target) for ref, key in keys.items()}


def review(batch, reader):
    target, rows = batch
    bid = target["id"]
    first = next(iter(rows))
    digest = rows[first].get("documents")
    system = DOCUMENT_SYSTEM if digest else SYSTEM
    payload = {"target": target}
    if digest:
        supplement = rows[first].get("supplement")
        originals = records.sources(reader.state, digest)
        if not originals:
            records.record(reader.state, "score-checks", benchmark=bid, source_input=digest, error="sources unavailable")
            common.warn(f"{bid}: saved documents unavailable")
            return {}
        sources = records.passages(originals, exclude=() if supplement else target.get("other_sources", ()))
        payload["sources"], values = records.numbered(sources)
    else:
        keys, request = row_request(rows)
        payload.update(request)
        if any(row.get("other_run_sources") for row in rows.values()):
            payload["source_note"] = ("other_run_sources counts citations on other rows of the same board. "
                                      "Check whether its title spans editions. Only evidence specific to the run "
                                      "can resolve its edition on a mixed board.")

    def parse(reply):
        answers = store.parse_json(reply, list)
        return table_decisions(answers, keys, target, rows) if "table" in payload else answers

    label = f"{bid}/{first}"
    message = json.dumps(payload, ensure_ascii=False)
    request_id = records.request_id(system, message)
    tags = {"benchmark": bid, "request_id": request_id, "source_input": digest, "rows": len(rows)}
    try:
        answers = reader.ask(label, message, parse, system=system, **tags)
        if digest:
            result = publications(answers, sources, values, payload, reader, label, tags)
            if supplement and supplement.get("date"):
                for row in result["results"]:
                    row["reported_at"] = supplement["date"]
            records.record(reader.state, "score-checks", **tags, validated=result)
            return {first: result}
        if "table" in payload:
            if reader.state is not None:
                checks = {ref: {"id": k, "problems": [], "validated": answers[k]} for ref, k in keys.items()}
                records.record(reader.state, "score-checks", benchmark=bid, request_id=request_id, rows=checks)
            return answers
    except api.Unavailable:
        return {}
    except (api.CallError, ValueError) as err:
        common.warn(f"{label}: {err}")
        reader.defer(batch, err)
        return {}

    by_id = {ref: [] for ref in keys}
    for answer in answers:
        if not isinstance(answer, dict):
            continue
        ids = answer.get("ids", answer.get("id"))
        if ids is None and len(keys) == len(answers) == 1:
            ids = list(keys)
        for ref in ids if isinstance(ids, list) else [ids]:
            if isinstance(ref, str) and ref in keys:
                by_id[ref].append(answer)
            elif ref is not None:
                common.warn(f"{label}: unknown ID {ref}")

    accepted, missing, checks = {}, {}, {}
    for ref, key in keys.items():
        matches = by_id[ref]
        problems = []
        try:
            if len(matches) != 1:
                raise ValueError("duplicate ID" if matches else "missing answer")
            accepted[key] = decision(rows[key], matches[0], target)
        except ValueError as err:
            problems.append(str(err))
            common.warn(f"{bid}/{key} ({ref}): {err}")
            missing[key] = rows[key]
        checks[ref] = {"id": key, "problems": problems, "validated": accepted.get(key)}
    if reader.state is not None:
        records.record(reader.state, "score-checks", benchmark=bid, request_id=request_id, rows=checks)
    if missing:
        # Keep the retry within the number of rows the reader actually covered.
        width = sum(bool(matches) for matches in by_id.values()) or len(missing)
        pending = list(missing.items())
        for start in range(0, len(pending), width):
            reader.defer((target, dict(pending[start:start + width])))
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

    def source_id(batch):
        target, rows = batch
        data = next(iter(rows.values()))
        if "documents" in data:
            return target["id"], data["documents"]

    selected, missing = queue.select_reads(args.state_dir, st, pending, limit, source_id)
    completed = set()
    attempted = 0

    def process(items, *, retry=False):
        nonlocal attempted
        routed = changed = False
        jobs = {}
        sent = finished = 0
        while True:
            while (len(jobs) < args.workers and sent < len(items)
                   and not reader.stopped.is_set() and not common.daily_deadline_reached()):
                batch = items[sent]
                jobs[pool.submit(review, batch, reader)] = batch[0]
                sent += 1
            if finished >= 16 or (finished and not jobs):
                if changed:
                    common.write_jsonl(args.state_dir / "score_reviews.jsonl", list(reviews.values()))
                reader.progress(len(completed), queued)
                finished, changed = 0, False
            if not jobs:
                break
            done, _ = wait(jobs, return_when=FIRST_COMPLETED)
            for future in done:
                evaluation = jobs.pop(future)
                for key, fields in future.result().items():
                    if evaluation.get("editions") and any(
                            r.get("edition_id") for r in fields.get("results", [fields])):
                        routed = True
                    reviews[key] = {"id": key, "benchmark": evaluation["id"], "fields": fields,
                                    "criteria": DOCUMENT_CRITERIA_ID if "results" in fields else CRITERIA_ID,
                                    "reader": model, "checked": today.isoformat()}
                    completed.add(key)
                    changed = True
            finished += len(done)
        if not retry:
            attempted += sent
        return routed

    with ThreadPoolExecutor(args.workers) as pool:
        for items in reader.passes(selected):
            routed = process(items, retry=reader.retrying)
            # A family reading can identify an edition. Only the original source goes to that edition.
            if routed and not reader.stopped.is_set():
                seen = {key for _, rows in pending for key in rows}
                extra = []
                for target, rows in queue_batches():
                    new = {k: r for k, r in rows.items() if k not in seen}
                    if new:
                        extra.append((target, new))
                        queued += len(new)
                pending.extend(extra)
                if limit is not None:
                    extra = extra[:limit - len(selected)]
                if extra:
                    selected.extend(extra)
                    process(extra)
    total = len({key for _, rows in selected[:attempted] for key in rows})
    reviewed = len(completed)
    ok = sum(rows.keys() <= completed for _, rows in selected[:attempted])
    stats = dict(attempted=attempted, ok=ok, failed=attempted - ok, reviewed=reviewed, queued=queued, selected=total,
                 remaining=queued - reviewed, waiting=queued - total - missing, incomplete=total - reviewed)
    if missing:
        stats["missing_sources"] = missing
    stats["unresolved"] = sum(len(reviews[key]["fields"].get("unresolved", [])) for key in completed)
    if reader.stopped.is_set():
        stats["unavailable"] = True
    common.say("RESULT " + json.dumps(stats))
    return 3 if stats.get("unavailable") else int(bool(stats["incomplete"] or (args.backfill and missing)))


if __name__ == "__main__":
    raise SystemExit(main())
