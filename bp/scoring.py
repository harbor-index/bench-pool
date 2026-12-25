"""Select the best supported full-set task outcome. Keep all original units for review."""

import datetime
import math


def assess(s, tasks):
    """The reader determines meaning and coverage. Only explicit judgments can qualify."""
    if s.get("audit") in ("unknown", "contradicted"):
        return None, "unconfirmed by review"
    if s.get("via"):
        return None, "variant"
    if s.get("scope") in ("subset", "variant"):
        return None, s["scope"]
    if s.get("lower_is_better") or s.get("direction") == "lower_is_better":
        return None, "direction"
    if s.get("scope") == "unresolved_protocol" or s.get("measure") == "unknown":
        return None, "incomplete evidence"
    if s.get("measure") is None:
        if not s.get("model") or not s.get("url"):
            return None, "incomplete evidence"
        return None, "unreviewed"
    if s["measure"] != "task_success" or s.get("primary") is not True:
        return None, "other metric"
    if "unknown" in (s.get("scope"), s.get("direction"), s.get("setting"), s.get("unit")):
        return None, "incomplete evidence"
    if s.get("direction") != "higher_is_better":
        return None, "direction"
    if s.get("scope") != "overall":
        return None, "scope"
    setting = s.get("setting")
    if s.get("version") == "unknown" or s.get("model") == "unknown" or (setting == "standard_agent" and s.get("agent") == "unknown"):
        return None, "incomplete evidence"
    if setting == "nonstandard":
        return None, "nonstandard protocol"
    if (setting not in ("standard_agent", "standard_model") or not s.get("model")
            or not s.get("protocol") or (setting == "standard_agent" and not s.get("agent"))):
        return None, "incomplete evidence"
    if (s.get("source") == "unknown" or not all(s.get(k) for k in ("metric", "source", "url"))
            or not (s.get("quote") or s.get("review_id"))):
        return None, "source unconfirmed"

    value, scale, unit = s.get("score"), s.get("scale"), s.get("unit")
    if not all(type(v) in (float, int) and math.isfinite(v) for v in (value, scale)):
        return None, "unknown scale"
    if not 0 <= value <= scale or scale <= 0:
        return None, "out of range"
    n = s.get("denominator")
    if n is not None and (type(n) is not int or n <= 0 or (tasks is not None and n != tasks)):
        return None, "conflicting denominator"
    if unit == "count":
        if n is None or n != tasks or n != scale or int(value) != value:
            return None, "unverified denominator"
    elif (unit, scale) not in (("percent", 100), ("fraction", 1)):
        return None, "unknown scale"
    return value * 100 / scale, None


def follow_up(evidence, best):
    """Investigate a possible full-set result even before the first confirmed score."""
    gaps = []
    for s in evidence:
        if s.get("excluded") not in ("incomplete evidence", "source unconfirmed", "conflicting denominator",
                                    "unverified denominator"):
            continue
        if (s.get("measure") != "task_success" or s.get("primary") is not True or s.get("via")
                or s.get("scope") in ("subset", "variant", "unresolved_protocol")
                or s.get("setting") == "nonstandard" or s.get("direction") == "lower_is_better"):
            continue
        scale = {"percent": 100, "fraction": 1, "count": s.get("denominator")}.get(s.get("unit"))
        if not scale or s.get("scale") != scale:
            continue
        pct = s["score"] * 100 / scale
        if 0 <= pct <= 100 and (not best or pct > best["pct"]):
            gaps.append({"pct": pct, "model": s.get("model"), "url": s.get("url"),
                         "source": s.get("source"), "reason": s["excluded"]})
    return max(gaps, key=lambda g: g["pct"], default=None)


def select(scores, tasks, *, today=None):
    """One qualifying setting is sufficient, wherever it appeared in the source table."""
    evidence = []
    for raw in scores:
        if raw.get("score") is None:
            continue
        s = dict(raw)
        s.pop("context", None)
        if s.get("date"):
            try:
                datetime.date.fromisoformat(str(s["date"]))
            except ValueError:
                s["raw_date"], s["date"] = s["date"], None
        s["pct"], s["excluded"] = assess(s, tasks)
        if s.pop("version_unclear", False) and not s["excluded"]:
            s["pct"], s["excluded"] = None, "edition unclear"
        if today and s.get("date") and s["date"] > today.isoformat():
            s["pct"], s["excluded"] = None, "future date"
        evidence.append(s)

    eligible = (s for s in evidence if not s["excluded"])
    return max(eligible, key=lambda s: (s["pct"], s.get("date") or ""), default=None), evidence
