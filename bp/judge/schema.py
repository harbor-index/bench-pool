"""Validate response structure and resolve passage IDs against the supplied documents."""
from __future__ import annotations

import math
import re

from bp.common import AREAS, MODES
from bp.judge import records

INCLUDE = ("yes", "no", "unreadable")
EDITION_KINDS = ("initial", "patch", "revision", "track", "subset")
TASKS = ("public", "partial", "not_released", "not_stated")
SUBSET_PURPOSE = ("domain", "difficulty", "verified", "train", "dev_test", "lite", "language", "capability", "other")
TRAJECTORIES = ("yes", "no", "not_stated")
ORACLE = ("yes", "partial", "no", "not_stated")
VERIFIER = ("tests", "state_check", "exact_match", "llm_judge", "expert_rubric", "human", "other")
ORIGIN = ("real_artifacts", "expert_written", "generated", "reformed", "crowd", "other")
HARBOR = ("authors", "third_party", "no", "not_stated")
RESULT_FIELDS = {
    "measure": ("task_success", "error", "rating", "loss", "other", "unknown"),
    "unit": ("percent", "fraction", "count", "native", "unknown"),
    "direction": ("higher_is_better", "lower_is_better", "unknown"),
    "scope": ("overall", "subset", "variant", "unknown"),
    "setting": ("standard_agent", "standard_model", "nonstandard", "unknown"),
}
REF_KEYS = ("evaluation", "highlight", "design", "identity", "edition", "tasks", "verifier", "origin",
            "trajectories", "oracle", "harbor_format")

LIMITS = {"highlight": 160, "why_not": 160, "problem": 160, "design": 300,
          "why": 160, "name": 80}

DOMAIN_ENUMS = {"area": {str(k): v[0] for k, v in AREAS.items()},
                "sub": {str(k): v[1] for k, v in AREAS.items()}}
ENUMS = {
    "screen": {**DOMAIN_ENUMS, "mode": list(MODES)},
    "profile": {**DOMAIN_ENUMS, "include": list(INCLUDE), "release.tasks": list(TASKS), "release.subsets[].purpose": list(SUBSET_PURPOSE),
                "release.trajectories": list(TRAJECTORIES), "release.oracle": list(ORACLE),
                "release.verifier[]": list(VERIFIER), "release.origin[]": list(ORIGIN),
                "harbor_format": list(HARBOR), "edition.kind": list(EDITION_KINDS),
                "refs keys": list(REF_KEYS)},
}

EXAMPLES = {
    "screen": [
        {"id": "r-0000000000", "bench": True, "why": "An agent fixes real GitHub issues in a container and is scored by hidden tests.",
         "name": "Example-Bench", "mode": "agentic", "area": 1, "sub": "Repo issue/test", "mm": False},
        {"id": "r-1111111111", "bench": False, "why": "A training method evaluated on existing benchmarks."},
    ],
    "profile": {
        "id": "", "include": "", "area": None, "sub": None,
        "highlight": None, "why_not": None, "problem": "", "design": "",
        "relationship": None, "identity_note": None,
        "edition": {"name": "", "kind": "", "change": "",
                    "compared_to": None, "tasks": "", "environment": "", "grading": ""},
        "evaluation": None, "other_sources": [], "collection_count_id": None,
        "populations": [{"id": "main", "name": "", "use": "", "protocol": "", "count_id": None, "refs": []}],
        "release": {
            "tasks": "", "tasks_url": None, "subsets": [{"name": "", "purpose": "", "size": None, "note": ""}],
            "trajectories": "", "oracle": "", "verifier": [], "verifier_note": None,
            "origin": [], "origin_note": None, "reformed_from": []},
        "harbor_format": "not_stated",
        "refs": {key: [] for key in REF_KEYS},
    },
}


def clip(value, limit: int) -> str:
    """Shorten politely: at a word boundary, with an ellipsis, never over `limit`."""
    text = re.sub(r"\s+", " ", str(value)).strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if " " in cut[limit // 2:]:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;:") + "…"


def _text(row: dict, key: str, limit: int, problems: list[str], label: str | None = None) -> str | None:
    value = row.get(key)
    if value is None or not str(value).strip():
        return None
    out = clip(value, limit)
    if len(re.sub(r"\s+", " ", str(value)).strip()) > limit:
        problems.append(f"{label or key} shortened to {limit} characters")
    return out


def _enum(value, allowed, default, problems: list[str], label: str):
    if value in allowed:
        return value
    if value is not None:
        problems.append(f"{label}: unknown value {str(value)[:40]!r}, set to {default!r}")
    return default


def _enum_list(value, allowed, problems: list[str], label: str) -> list[str]:
    if value is None or value == "not_stated":
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        problems.append(f"{label}: not a list, emptied")
        return []
    out = []
    for v in value:
        if v in allowed:
            if v not in out:
                out.append(v)
        elif v != "not_stated":
            problems.append(f"{label}: unknown value {str(v)[:40]!r} dropped")
    return out


def _int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value) and value == int(value) and value >= 0:
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"\s*\d[\d,]*\s*", value):
        return int(value.replace(",", ""))
    return None


def validate_screen(row, candidate: dict | None = None) -> tuple[dict | None, list[str]]:
    """A screen answer as a `screen.jsonl` row (without the stamps)."""
    problems: list[str] = []
    candidate = candidate or {}
    if not isinstance(row, dict):
        return None, ["answer is not an object"]
    rid = candidate.get("rid") or candidate.get("id") or row.get("id")
    if not rid:
        return None, ["no id"]
    forced = candidate.get("origin") == "adapter_list"      # the team's own list of benchmarks
    bench = row.get("bench")
    if not isinstance(bench, bool):
        if forced:
            bench = True
        else:
            return None, [f"bench must be true or false, got {str(bench)[:30]!r}"]
    if forced and not bench:
        bench = True
        problems.append("bench set to true: the record comes from the Adapter List")
    out = {"id": rid, "bench": bench, "why": _text(row, "why", LIMITS["why"], problems) or ""}
    if not bench:
        return out, problems
    if row.get("mode") not in MODES:
        return None, [f"mode must be one of {', '.join(MODES)}, got {str(row.get('mode'))[:30]!r}"]
    area = _int(row.get("area", row.get("cls")))
    if area not in AREAS:
        return None, [f"unknown area, expected one of {list(AREAS)}, got {str(row.get('area'))[:30]!r}"]
    sub = _enum(row.get("sub"), AREAS[area][1], None, problems, f"sub for area {area}")
    name = _text(row, "name", LIMITS["name"], problems) or clip(candidate.get("title") or "", LIMITS["name"])
    if not name:
        return None, ["a benchmark needs a name"]
    mm = row.get("mm")
    if not isinstance(mm, bool):
        if mm is not None:
            problems.append("mm was not true/false, set to false")
        mm = False
    out.update({"name": name, "mode": row["mode"], "area": area, "sub": sub, "mm": mm})
    return out, problems


# ------------------------------------------------------------------ profile

def _subsets(value, problems: list[str]) -> list[dict]:
    if value in (None, "not_stated"):
        return []
    if not isinstance(value, list):
        problems.append("release.subsets: not a list, emptied")
        return []
    out = []
    for item in value[:12]:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            problems.append("release.subsets: an entry without a name dropped")
            continue
        entry = {"name": clip(item["name"], 60),
                 "purpose": _enum(item.get("purpose"), SUBSET_PURPOSE, "other", problems, f"subset {clip(item['name'], 30)} purpose"),
                 "size": _int(item.get("size"))}
        if str(item.get("note") or "").strip():
            entry["note"] = clip(item["note"], 120)
        out.append(entry)
    if len(value) > 12:
        problems.append(f"release.subsets: kept the first 12 of {len(value)}")
    return out


def validate_profile(row, text, bench_id=None, *, sections=None):
    """Bind facts to the original passages. Do not infer or rename the evaluation."""
    if not isinstance(row, dict) or row.get("include") not in INCLUDE:
        return None, ["expected an object with include yes, no or unreadable"]
    problems = []
    docs = records.documents(text, sections or [])
    sources = records.passages(docs)
    refs = row.get("refs") or {}
    if not isinstance(refs, dict):
        return None, ["refs must map facts to passage IDs"]
    citations = {}
    for key in REF_KEYS:
        if refs.get(key):
            try:
                citations[key] = records.citation(sources, refs[key])
            except ValueError as err:
                return None, [f"{key}: {err}"]

    _, values = records.numbered(sources)
    populations = {}
    for item in row.get("populations") or []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
            return None, ["missing population id"]
        key = item["id"]
        if key in populations:
            return None, [f"duplicate population id: {key}"]
        try:
            evidence = records.citation(sources, item.get("refs"))
        except ValueError as err:
            return None, [f"population {key}: {err}"]
        populations[key] = {field: item.get(field) for field in ("name", "use", "protocol")}
        populations[key]["refs"] = evidence["refs"]
        if item.get("count_id"):
            try:
                ref, size = records.count(item, "count_id", values)
            except ValueError as err:
                problems.append(str(err))
                continue
            populations[key]["count"] = size
            if ref not in populations[key]["refs"]:
                populations[key]["refs"].append(ref)
            if key == "main":
                citations["tasks_count"] = records.citation(sources, [ref])

    counts = {"tasks_count": populations.get("main", {}).get("count")}
    for key in ("tasks_count", "collection_count"):
        field = key + "_id"
        if row.get(field) is not None and (key == "collection_count" or "populations" not in row):
            try:
                ref, counts[key] = records.count(row, field, values)
                citations[key] = records.citation(sources, [ref])
            except ValueError as err:
                problems.append(str(err))
    include = row["include"]
    out = {"id": bench_id or row.get("id"), "include": include,
           "refs": {k: v["refs"] for k, v in citations.items()},
           "quotes": {k: v["quote"] for k, v in citations.items()},
           "evidence": {k: v["urls"] for k, v in citations.items()}}
    area = _int(row.get("area"))
    if area in AREAS:
        out["area"] = area
        out["sub"] = _enum(row.get("sub"), AREAS[area][1], None, problems, f"sub for area {area}")
    else:
        if row.get("area") is not None or row.get("sub") is not None:
            problems.append("invalid domain")
        out.update(area=None, sub=None)
    for key in ("highlight", "why_not", "problem", "design"):
        out[key] = _text(row, key, LIMITS[key], problems)
    if include != "yes":
        out["highlight"] = None
        for key in ("refs", "quotes", "evidence"):
            out[key].pop("highlight", None)
    if include == "yes" and not out["highlight"]:
        return None, ["missing highlight"]
    if include == "no" and not out["why_not"]:
        return None, ["missing exclusion reason"]
    if include != "unreadable" and not (out["design"] or out["problem"]):
        return None, ["missing description"]
    out["evaluation"] = str(row.get("evaluation") or "").strip() or None
    if "populations" in row:
        out["populations"] = populations
    out["tasks_count"] = counts.get("tasks_count")
    out["collection_count"] = counts.get("collection_count")
    other = row.get("other_sources") or []
    if not isinstance(other, list) or not all(isinstance(k, str) and k in sources for k in other):
        return None, ["other_sources must identify supplied documents"]
    if other:
        out["other_sources"] = sorted(set(other))

    rel = row.get("release") or {}
    if not isinstance(rel, dict):
        return None, ["release must be an object"]
    tasks_url = rel.get("tasks_url")
    if tasks_url and (not isinstance(tasks_url, str) or not re.fullmatch(r"https?://\S+", tasks_url)
                      or tasks_url not in text):
        problems.append("tasks_url absent from the material")
        tasks_url = None
    release = {"tasks_url": tasks_url, "subsets": _subsets(rel.get("subsets"), problems)}
    required = {"evaluation"} if out["evaluation"] else set()
    for key, choices in (("tasks", TASKS), ("trajectories", TRAJECTORIES), ("oracle", ORACLE)):
        release[key] = _enum(rel.get(key), choices, "not_stated", problems, key)
        if release[key] != "not_stated":
            required.add(key)
    for key, choices in (("origin", ORIGIN), ("verifier", VERIFIER)):
        release[key] = _enum_list(rel.get(key), choices, problems, key)
        release[key + "_note"] = str(rel.get(key + "_note") or "").strip() or None
        if release[key]:
            required.add(key)
    names = rel.get("reformed_from")
    release["reformed_from"] = [n for n in names if isinstance(n, str)] if isinstance(names, list) else []
    out["release"] = release
    harbor = _enum(row.get("harbor_format"), HARBOR, "not_stated", problems, "harbor_format")
    if harbor != "not_stated":
        required.add("harbor_format")
    out["harbor_format"] = {"value": harbor, "quote": out["quotes"].get("harbor_format"),
                            "url": out["evidence"].get("harbor_format", [None])[0]}
    if row.get("relationship") in ("related", "unrelated", "uncertain"):
        out["relationship"] = row["relationship"]
        out["identity_note"] = _text(row, "identity_note", 300, problems)
        if row["relationship"] == "unrelated":
            required.add("identity")
    edition = row.get("edition")
    if edition:
        if not isinstance(edition, dict) or not edition.get("name") or "edition" not in citations:
            return None, ["edition needs a name and passage IDs"]
        doc = docs[refs["edition"][0].partition(".")[0]]
        out["edition"] = {k: edition[k] for k in ("name", "kind", "change", "compared_to",
                                                   "tasks", "environment", "grading") if isinstance(edition.get(k), str)}
        out["edition"].update(quote=out["quotes"]["edition"], source=doc["kind"], url=doc["url"])
    if missing := required - citations.keys():
        return None, ["missing passage IDs for " + ", ".join(sorted(missing))]
    return out, problems


def is_good_profile(row: dict) -> bool:
    """Does a stored profile row carry a real answer (for `common.keep_good`)?"""
    return row.get("include") in ("yes", "no")


def is_good_screen(row: dict) -> bool:
    return isinstance(row.get("bench"), bool)
