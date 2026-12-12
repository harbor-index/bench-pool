"""Decide whether a reported result can support a benchmark-wide percentage."""

import datetime
import math
import re

SUBSET = re.compile(
    r"\b(subset|cohort|lite|easy|hard|pilot|starter|ablation|sampled|dev|split|subtask|subgroup|tier|diagnostic)\b",
    re.I,
)
OTHER = re.compile(
    r"\b(lower|error|failures?|harmful|violations?|attack|asr|brier|elo|loss|cost|leakage|unsafe|toxicity|refusal|risk|jailbreak|f1|auc|bleu|rouge|reward|win rate|recall|precision|hallucination)\b|↓",
    re.I,
)
COUNT = re.compile(
    r"(?:tasks? (?:completed|solved|passed|resolved)|task pass count|solve count|successes)(?: out of \d+(?: test episodes)?)?"
)
RATE = re.compile(
    r"(?:(?:overall|average|mean|aggregate|test|full|strict|exact|joint|task|answer|question|multiple choice|agent|end to end|top 1|classification|execution|zero shot|few shot|five shot|closed book|pass@1|problem|benchmark|micro|macro|final|qa|vqa) )*(accuracy|pass@1|pass rate|success rate|completion rate|solve rate|resolution rate|resolved rate|exact match(?: rate)?|% resolved)(?: on (?:test|full benchmark))?"
)


def normalized(value):
    return re.sub(r"[\s_–-]+", " ", str(value or "").lower()).strip()


def assess(s, tasks):
    """Return a percentage or an explicit reason to keep the original units."""
    if s.get("audit") in ("unknown", "contradicted"):
        return None, "unconfirmed by review"
    value, scale = s.get("score"), s.get("scale")
    metric = normalized(s.get("metric"))
    context = " ".join(normalized(s.get(k)) for k in ("metric", "protocol", "instrument", "version"))
    if SUBSET.search(context) or SUBSET.search(s.get("quote") or ""):
        return None, "subset"
    if OTHER.search(context) or s.get("lower_is_better"):
        return None, "other metric"
    if s.get("direction", "higher_is_better") != "higher_is_better":
        return None, "direction"
    if s.get("scope", "overall") != "overall" or s.get("primary", True) is not True:
        return None, "scope"
    if not all(type(v) in (float, int) and math.isfinite(v) for v in (value, scale)):
        return None, "unknown scale"
    if not 0 <= value <= scale or scale <= 0:
        return None, "out of range"
    if COUNT.fullmatch(metric):
        stated = re.search(r"out of (\d+)", metric)
        if stated and int(stated[1]) != scale:
            return None, "conflicting denominator"
        if not (int(value) == value and scale == tasks and scale == int(scale)):
            return None, "unverified denominator"
    elif scale not in (1, 100) or not RATE.fullmatch(metric):
        return None, "unverified metric"
    return value * 100 / scale, None


def select(scores, tasks, fallback_boards):
    """Prefer a primary profile protocol. Never maximize across unlike protocols."""
    evidence = []
    for raw in scores:
        if raw.get("via") or raw.get("score") is None:
            continue
        s = dict(raw)
        if s.get("date"):
            try:
                datetime.date.fromisoformat(str(s["date"]))
            except ValueError:
                s["raw_date"], s["date"] = s["date"], None
        s["pct"], s["excluded"] = assess(s, tasks)
        evidence.append(s)
    usable = [s for s in evidence if s["pct"] is not None]
    firm = [s for s in usable if s.get("board") not in fallback_boards]
    usable = firm or usable

    def group(s):
        return tuple(normalized(s.get(k)) for k in ("metric", "version", "protocol", "instrument"))

    anchors = [s for s in usable if s["source"] == "paper"] or usable
    groups = {group(s) for s in anchors}
    eligible = [s for s in usable if len(groups) == 1 and group(s) in groups]
    for s in evidence:
        if not s["excluded"] and s not in eligible:
            s["excluded"] = "different protocol" if s in usable else "fallback source"
    best = max(eligible, key=lambda s: (s["pct"], s.get("date") or ""), default=None)
    return best, evidence
