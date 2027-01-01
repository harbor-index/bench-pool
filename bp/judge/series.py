"""Compare related evaluations without changing any edition's rating or score."""
import json
from collections import defaultdict

from bp.judge import queue, records

SYSTEM = (queue.PROMPTS / "series.md").read_text()


def eligible(bench, st):
    profile = st["profiles"].get(bench["id"], {})
    return (queue.reviewed(profile) and bool(profile.get("input"))
            and (not bench.get("parent") or bool(profile.get("edition"))))


def directories(st):
    """A linked family needs its own identified edition or task set to enter sampling."""
    from bp.priority import top_of

    roots = {top_of(b["id"], st["by_id"]) for b in st["benchmarks"]
             if b.get("parent") and eligible(b, st)}
    return {bid for bid in roots if (p := st["profiles"].get(bid))
            and not p.get("edition") and p.get("populations") == {}}


def rateable(bench, st):
    return bench["id"] not in st.get("directories", ()) and eligible(bench, st)


def member(bench, st):
    bid = bench["id"]
    profile = st["profiles"][bid]
    quotes = profile.get("quotes", {})
    evidence = {k: quotes[k] for k in ("identity", "design", "evaluation", "tasks_count", "edition", "verifier")
                if quotes.get(k)}
    return {"target": records.target(bench, profile), "family_entry": not bench.get("parent"), "evidence": evidence,
            "best": st.get("best_results", {}).get(bid)}


def comparisons(st, ids=None):
    """Only a change to the material being compared reopens a family decision."""
    from bp.priority import top_of

    families = defaultdict(list)
    for bench in st["benchmarks"]:
        if rateable(bench, st):
            families[top_of(bench["id"], st["by_id"])].append(bench)
    for root, benches in families.items():
        if len(benches) < 2:
            continue
        if ids is not None and root not in ids and not any(b["id"] in ids for b in benches):
            continue
        members = {b["id"]: member(b, st) for b in benches}
        message = json.dumps(members, ensure_ascii=False, sort_keys=True)
        key = records.request_id(SYSTEM, message)
        saved = st.get("series", {}).get(root, {})
        job = {"id": root, "name": st["by_id"][root]["name"] + " · editions",
               "members": list(members), "message": message, "fingerprint": key}
        yield job, saved.get("editions") if saved.get("fingerprint") == key else None


def decisions(st):
    """Set aside a family during a new comparison without suppressing its ratings."""
    out = {}
    for job, choices in comparisons(st):
        if choices is None:
            choices = {bid: {"sample": None, "reason": "Edition comparison pending."} for bid in job["members"]}
        out.update(choices)
    return out


def validate(answer, members):
    choices = answer.get("editions")
    if not isinstance(choices, dict) or set(choices) != set(members):
        raise ValueError("return one sampling decision per supplied edition")
    result = {}
    for bid, row in choices.items():
        if not isinstance(row, dict) or "sample" not in row or row["sample"] not in [None, *members]:
            raise ValueError("sample must be a supplied ID or null")
        reason = row.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("explain each sampling decision")
        result[bid] = {"sample": row["sample"], "reason": reason.strip()}
        if row["sample"] not in (None, bid):
            if not isinstance(row.get("same_work"), bool):
                raise ValueError("when selecting a different edition, supply same_work as a boolean")
            result[bid]["same_work"] = row["same_work"]
    for row in result.values():
        sample = row["sample"]
        if sample is not None and result[sample]["sample"] != sample:
            raise ValueError("each selected sample must point to itself")
    return result
