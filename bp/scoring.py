"""Select the best supported full-set task outcome. Keep all original units for review."""

import datetime
import math


def assess(s, tasks):
    """The reader determines meaning and coverage. Only explicit judgments can qualify."""
    if s.get("conflict"):
        return None, "conflicting " + s["conflict"]
    if s.get("audit") in ("unknown", "contradicted"):
        return None, "unconfirmed by review"
    if s.get("via"):
        return None, "variant"
    if s.get("scope") in ("subset", "variant"):
        return None, s["scope"]
    if s.get("scope") == "unresolved_protocol" or s.get("measure") == "unknown":
        return None, "incomplete evidence"
    if s.get("measure") is None:
        if not s.get("model") or not s.get("url"):
            return None, "incomplete evidence"
        return None, "unreviewed"
    if s.get("primary") is not True:
        return None, "secondary metric"
    if "unknown" in (s.get("scope"), s.get("direction"), s.get("setting"), s.get("unit")):
        return None, "incomplete evidence"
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
    if type(value) not in (float, int) or not math.isfinite(value):
        return None, "out of range"
    n = s.get("denominator")
    if n is not None and (type(n) is not int or n <= 0 or (tasks is not None and n != tasks)):
        return None, "conflicting denominator"
    if s["measure"] != "task_success":
        return None, "other metric"
    if s.get("lower_is_better") or s.get("direction") != "higher_is_better":
        return None, "direction"
    if type(scale) not in (float, int) or not math.isfinite(scale):
        return None, "unknown scale"
    if not 0 <= value <= scale or scale <= 0:
        return None, "out of range"
    if unit == "count":
        if n is None or n != scale or int(value) != value:
            return None, "unverified denominator"
    elif (unit, scale) not in (("percent", 100), ("fraction", 1)):
        return None, "unknown scale"
    return value * 100 / scale, None


def summary(row):
    keys = ("pct", "score", "unit", "denominator", "metric", "model", "agent", "setting", "version",
            "date", "reported_at", "model_released", "release_source", "protocol", "source", "url",
            "run_source", "population", "population_name")
    return {k: row[k] for k in keys if row.get(k) is not None}


def model_dates(boards, today):
    """Index explicit release dates by exact model label. Never strip a version or effort."""
    dates = {}
    for board in boards:
        for row in board.get("scores", ()):
            name = row.get("model")
            url = row.get("url") or board.get("url")
            if not name or not url or not row.get("model_released"):
                continue
            try:
                day = datetime.date.fromisoformat(str(row["model_released"]))
            except ValueError:
                continue
            if day <= today:
                key = (day.isoformat(), (row.get("org") or "").casefold())
                dates.setdefault(name.casefold(), {}).setdefault(key, url)
    return {name: (*key, url) for name, entries in dates.items()
            if len(entries) == 1 for key, url in entries.items()}


def coverage(evidence):
    """Count distinct model labels, including runs reported in the benchmark's own units."""
    models = {}
    for row in evidence:
        if row.get("excluded") not in (None, "other metric") or row.get("population") != "main":
            continue
        name = row["model"].casefold()
        if name not in models or (row.get("model_released") or "") > (models[name].get("model_released") or ""):
            models[name] = row
    if not models:
        direct = [r for r in evidence if r.get("primary") and not r.get("via") and not r.get("edition_id")
                  and r.get("population") in (None, "main")]
        subsets = sum(r.get("excluded") == "subset" for r in direct)
        unresolved = sum(r.get("excluded") == "incomplete evidence" for r in direct)
        return {"labels": 0, "subsets": subsets, "unresolved": unresolved} if subsets or unresolved else {}
    dated = sorted((s for s in models.values() if s.get("model_released")),
                   key=lambda s: (s["model_released"], s["model"]), reverse=True)
    return {"labels": len(models), "dated": len(dated),
            "releases": [{"model": r["model"], "released": r["model_released"],
                          "url": r.get("release_source") or r["url"]} for r in dated[:6]]}


def reported(evidence):
    """Keep native results in their own units, comparing only like runs from the same source."""
    leaders = {}
    for row in evidence:
        if row.get("excluded") != "other metric" or not row.get("population_name"):
            continue
        source = row.get("context_url") if row.get("source") == "leaderboard" else None
        key = (source or row.get("url"), *(row.get(k) for k in (
            "population", "metric", "unit", "scale", "denominator", "direction", "protocol")))
        current = leaders.get(key)
        better = min if row["direction"] == "lower_is_better" else max
        if current is None or better(current["score"], row["score"]) != current["score"]:
            leaders[key] = row
    return [dict(summary(r), direction=r["direction"], measure=r["measure"], reason=r.get("reason"))
            for r in leaders.values()]


def recent(evidence, best):
    """Keep the latest dated comparison and most recent model release distinct from the maximum."""
    if not best:
        return {}
    result = {}
    for field, name in (("date", "latest_result"), ("model_released", "latest_model")):
        newer = (s for s in evidence if not s["excluded"] and (s.get(field) or "") > (best.get(field) or ""))
        row = max(newer, key=lambda s: (s[field], s["pct"], s.get("date") or ""), default=None)
        if row and summary(row) not in result.values():
            result[name] = summary(row)
    return result


def follow_up(evidence, best):
    """Investigate a possible full-set result even before the first confirmed score."""
    gaps = []
    for s in evidence:
        if s.get("population") not in (None, "main") or (s.get("edition_id") and not s.get("population")):
            continue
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
            fields = ("model", "agent", "metric", "url", "source", "date", "protocol", "version", "scope", "setting")
            gaps.append({**{k: s[k] for k in fields if s.get(k)}, "pct": pct,
                         "reason": s["excluded"], "detail": s.get("reason")})
    return max(gaps, key=lambda g: g["pct"], default=None)


def comparisons(evidence):
    """Keep independent population leaders out of the main ranking."""
    leaders = {}
    for row in evidence:
        if row.get("excluded") == "other population":
            key = row["population"]
            if key not in leaders or row["population_pct"] > leaders[key]["pct"]:
                leaders[key] = summary(dict(row, pct=row["population_pct"]))
    return leaders


def select(scores, tasks, *, today=None, populations=None):
    """One qualifying setting is sufficient, wherever it appeared in the source table."""
    evidence = []
    for raw in scores:
        if raw.get("score") is None:
            continue
        s = dict(raw)
        s.pop("context", None)
        s.pop("other_run_sources", None)
        for key in ("date", "model_released"):
            if not s.get(key):
                continue
            try:
                s[key] = datetime.date.fromisoformat(str(s[key])).isoformat()
            except ValueError:
                s[f"raw_{key}"], s[key] = s[key], None
        if today and (s.get("model_released") or "") > today.isoformat():
            s["raw_model_released"], s["model_released"] = s["model_released"], None
        population = s.get("population")
        group = (populations or {}).get(population, {})
        if group:
            s["population_name"] = group["name"]
        s["pct"], s["excluded"] = assess(s, group.get("count") if group else tasks)
        if today and s.get("date") and s["date"] > today.isoformat():
            s["pct"], s["excluded"] = None, "future date"
        if s["pct"] is not None and populations is not None:
            if not group:
                s["pct"], s["excluded"] = None, "incomplete evidence"
            elif population != "main":
                s["population_pct"] = s["pct"]
                s["pct"], s["excluded"] = None, "other population"
        evidence.append(s)

    eligible = (s for s in evidence if not s["excluded"])
    return max(eligible, key=lambda s: (s["pct"], s.get("date") or ""), default=None), evidence
