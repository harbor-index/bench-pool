"""What a judge's answer must look like, for both tasks and both backends.

`validate_screen` and `validate_profile` return `(clean_row, problems)`:
- `clean_row` is None when the answer cannot be used (the reasons are in `problems`);
- otherwise `problems` lists what was repaired: a field shortened, an unknown value
  dropped, a fact downgraded to "not_stated" because its quote is not in the text.

Rules for quotes (docs/design.md): a quote must occur in the text that was read. Text is
compared after Unicode folding with everything but letters and digits removed, so line
breaks, ligatures, curly quotes, dashes and the stray spaces of HTML-to-text do not matter.
Score and task total quotes preserve punctuation and numeric boundaries.
"..." in a quote means the model left words out; each side must occur, in order.

What happens when a quote is missing or not found:
    release.tasks         -> "not_stated", tasks_url dropped
    release.verifier      -> [] and no note        (the list has no "not_stated"; empty means it)
    release.origin        -> [] and no note, reformed_from []
    release.trajectories  -> "not_stated"
    release.oracle        -> "not_stated"
    harbor_format         -> {"value": "not_stated", "quote": null, "url": null}
    best_reported         -> null (also when the quote does not contain the number)
    quotes.highlight      -> the quote is dropped; `include` is a judgement and stays
"""
from __future__ import annotations

import math
import re
import unicodedata

from bp.common import AREAS, MODES

INCLUDE = ("yes", "no", "unreadable")
EDITION_KINDS = ("patch", "revision", "track", "subset")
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
    "source": ("paper", "abstract", "readme", "card", "page", "unknown"),
}
QUOTE_KEYS = ("tasks_count", "highlight", "design", "diagnostic", "limitation", "identity", "tasks", "verifier", "origin", "trajectories", "oracle")

LIMITS = {"highlight": 160, "why_not": 160, "problem": 160, "design": 300, "quote": 200, "note": 200,
          "why": 160, "name": 80}

DOMAIN_ENUMS = {"area": {str(k): v[0] for k, v in AREAS.items()},
                "sub": {str(k): v[1] for k, v in AREAS.items()}}
ENUMS = {
    "screen": {**DOMAIN_ENUMS, "mode": list(MODES)},
    "profile": {**DOMAIN_ENUMS, "include": list(INCLUDE), "release.tasks": list(TASKS), "release.subsets[].purpose": list(SUBSET_PURPOSE),
                "release.trajectories": list(TRAJECTORIES), "release.oracle": list(ORACLE),
                "release.verifier[]": list(VERIFIER), "release.origin[]": list(ORIGIN),
                "harbor_format.value": list(HARBOR), "edition.kind": list(EDITION_KINDS),
                "quotes keys": list(QUOTE_KEYS), "result": RESULT_FIELDS},
}

EXAMPLES = {
    "screen": [
        {"id": "r-0000000000", "bench": True, "why": "An agent fixes real GitHub issues in a container and is scored by hidden tests.",
         "name": "Example-Bench", "mode": "agentic", "area": 1, "sub": "Repo issue/test", "mm": False},
        {"id": "r-1111111111", "bench": False, "why": "A training method evaluated on existing benchmarks."},
    ],
    "profile": {
        "id": "bp-000000", "include": "yes", "area": 7, "sub": "Finance & Economics",
        "highlight": "Tasks are real month-end close files from accounting firms, checked by practising accountants.",
        "why_not": None,
        "problem": "Whether an agent can carry out multi-step accounting work on real company files.",
        "design": "The agent works in a sandbox with spreadsheets and a ledger tool. Each task ends with a state check on the output files; the score is the share of tasks passed.",
        "edition": None, "relationship": None, "identity_note": None,
        "tasks_count": 120,
        "release": {
            "tasks": "partial", "tasks_url": "https://huggingface.co/datasets/example-org/example-bench",
            "subsets": [{"name": "Public", "purpose": "dev_test", "size": 80, "note": "released"},
                        {"name": "Held-out", "purpose": "dev_test", "size": 40, "note": "kept private"}],
            "trajectories": "yes", "oracle": "not_stated",
            "verifier": ["state_check", "expert_rubric"],
            "verifier_note": "Scripts compare the output files with expected values; a rubric covers the written memo.",
            "origin": ["real_artifacts", "expert_written"], "origin_note": "Real close files, turned into tasks by accountants.",
            "reformed_from": []},
        "harbor_format": {"value": "authors", "quote": "Tasks are distributed in Harbor format.", "url": None},
        "best_reported": {"score": 32.5, "scale": 100, "metric": "task pass rate", "model": "Example Model 4",
                          "quote": "Example Agent with Example Model 4 passes 32.5% of all 120 tasks.", "scope": "overall",
                          "measure": "task_success", "unit": "percent", "denominator": 120, "source": "paper",
                          "setting": "standard_agent", "agent": "Example Agent", "reason": "Full evaluation using the default tools.",
                          "direction": "higher_is_better", "protocol": "standard", "version": "", "primary": True},
        "other_results": [],
        "quotes": {"tasks_count": "120 accounting tasks", "highlight": "sourced from the month-end close of 14 firms",
                   "tasks": "We release 80 tasks ... and keep 40 as a private test set",
                   "verifier": "each task ships with a script that checks the final state of the workbook",
                   "origin": "written by practising accountants from real close files",
                   "trajectories": "we also release all agent trajectories", "oracle": None},
    },
}


# ------------------------------------------------------------------ text comparison

def fold(text: str) -> str:
    """Letters and digits only, case-folded, after Unicode compatibility folding."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    return "".join(ch for ch in text if ch.isalnum())


class Text:
    """The text that was read, prepared once for many quote checks."""

    def __init__(self, text: str, *, literal=False):
        self.raw = text or ""
        self.literal = literal
        # Score citations must preserve decimal points, signs and column boundaries.
        self.normalize = (lambda s: " ".join(unicodedata.normalize("NFKC", s).split())) if literal else fold
        self.folded = self.normalize(self.raw)

    def has(self, quote, *, minimum=12) -> bool:
        """Does `quote` occur? "..." separates parts that must each occur, in order."""
        if not isinstance(quote, str):
            return False
        parts = [self.normalize(p) for p in re.split(r"\[?\s*(?:\.{3,}|…)\s*\]?", quote)]
        parts = [p for p in parts if p]
        if not parts or sum(len(p) for p in parts) < minimum or any(len(p) < 4 for p in parts):
            return False
        at = 0
        for part in parts:
            if self.literal and (part[0].isdigit() or part[-1].isdigit()):
                left = r"(?<![\d.+−-])" if part[0].isdigit() else ""
                right = r"(?!\d|[.,]\d)" if part[-1].isdigit() else ""
                match = re.compile(left + re.escape(part) + right).search(self.folded, at)
                if not match:
                    return False
                at = match.end()
                continue
            found = self.folded.find(part, at)
            if found < 0:
                return False
            at = found + len(part)
        return True

    def has_url(self, url) -> bool:
        if not isinstance(url, str) or not re.match(r"https?://\S+$", url.strip()):
            return False
        bare = re.sub(r"^https?://(www\.)?", "", url.strip()).rstrip("/.")
        return bool(bare) and fold(bare) in self.folded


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


def _number(value) -> float | int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value.strip().rstrip("%"))
        except ValueError:
            return None
    return None


CODES = re.compile(r"\b(not_stated|harbor_format|best_reported|tasks_url|real_artifacts|expert_written|llm_judge|state_check|exact_match|[BT]\d{1,2}\b)")


# ------------------------------------------------------------------ screen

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


def number_text(text):
    plain = unicodedata.normalize("NFKC", text).replace("−", "-")
    plain = re.sub(r"<(?:th|td)\b[^>]*>", " ", plain)
    return re.sub(r"(?<=\d),(?=\d{3}\b)|(?<=\d)\s+(?=%)", "", plain)


def score_numbers(quote):
    return [float(n) for n in re.findall(r"(?<![\d.])[+-]?(?:\d+(?:\.\d+)?|\.\d+)", number_text(quote))]


def result_fields(row, problems):
    """Fields interpreted by the reader for both publication and external results."""
    fields = {k: _enum(row.get(k), allowed, "unknown", problems, k)
              for k, allowed in RESULT_FIELDS.items() if k != "source"}
    for key, length in (("metric", 120), ("agent", 100), ("reason", 240), ("protocol", 200), ("version", 80)):
        fields[key] = _text(row, key, length, problems)
    scale = _number(row.get("scale"))
    return {**fields, "scale": scale if scale is not None and math.isfinite(scale) else None,
            "denominator": _int(row.get("denominator")), "primary": row.get("primary") is True}


def validate_profile(row, text: str | Text, bench_id: str | None = None, *, sections=None) -> tuple[dict | None, list[str]]:
    """A profile answer as the judged part of a `profiles.jsonl` row (without id stamps, `input`, `read`).

    `text` is exactly what the judge was given; every quote is checked against it.
    """
    problems: list[str] = []
    if not isinstance(row, dict):
        return None, ["answer is not an object"]
    hay = text if isinstance(text, Text) else Text(text)
    include = row.get("include")
    if include not in INCLUDE:
        return None, [f"include must be yes, no or unreadable, got {str(include)[:30]!r}"]

    score_text = Text(hay.raw, literal=True)
    quotes_in = row.get("quotes") if isinstance(row.get("quotes"), dict) else {}
    if row.get("quotes") is not None and not isinstance(row.get("quotes"), dict):
        problems.append("quotes: not an object, ignored")
    # A fact needs a single document. The catalogue heading is not a document.
    documents = [(url, Text(hay.raw[start:end], literal=True)) for _, url, start, end in sections or []]
    evidence = {}
    quotes: dict[str, str] = {}
    for key in QUOTE_KEYS:
        quote = quotes_in.get(key)
        if quote is None or not str(quote).strip():
            continue
        # Compact table cells can contain the whole count and its label.
        if key == "tasks_count":
            found = score_text.has(quote, minimum=4) and any(c.isalpha() for c in quote)
        else:
            found = hay.has(quote)
        if found and sections is not None:
            urls = {url for url, doc in documents if doc.has(quote, minimum=4 if key == "tasks_count" else 12)}
            if urls:
                evidence[key] = sorted(urls)
            else:
                found = False
        if found:
            quotes[key] = clip(quote, LIMITS["quote"])
        else:
            problems.append(f"quote for {key} is not in the text that was read: {clip(quote, 70)!r}")
    for key in quotes_in:
        if key not in QUOTE_KEYS:
            problems.append(f"quotes: unknown key {str(key)[:30]!r} dropped")

    out: dict = {"id": bench_id or row.get("id"), "include": include}
    if include != "unreadable":
        area = _int(row.get("area"))
        if area in AREAS:
            out["area"] = area
            out["sub"] = _enum(row.get("sub"), AREAS[area][1], None, problems, f"sub for area {area}")
        else:
            if row.get("area") is not None or row.get("sub") is not None:
                problems.append("profile domain missing or invalid, keeping the screen classification")
            out.update(area=None, sub=None)
    highlight = _text(row, "highlight", LIMITS["highlight"], problems)
    why_not = _text(row, "why_not", LIMITS["why_not"], problems)
    if include == "yes":
        if not highlight:
            return None, ["include is yes but there is no highlight"]
        if why_not:
            problems.append("why_not removed: include is yes")
        why_not = None
    else:
        if highlight:
            problems.append("highlight removed: include is not yes")
        highlight = None
        quotes.pop("highlight", None)
        if include == "no" and not why_not:
            return None, ["include is no but there is no reason in why_not"]
    out["highlight"], out["why_not"] = highlight, why_not
    out["problem"] = _text(row, "problem", LIMITS["problem"], problems)
    out["design"] = _text(row, "design", LIMITS["design"], problems)
    if include != "unreadable" and not (out["problem"] or out["design"]):
        return None, ["neither problem nor design is filled"]
    count = row.get("tasks_count")
    out["tasks_count"] = _int(count)
    if out["tasks_count"] is not None:
        count_text = re.sub(r"(?<=\d),(?=\d{3})", "", quotes.get("tasks_count", ""))
        if out["tasks_count"] <= 0 or not re.search(rf"(?<![\d.]){out['tasks_count']}(?!\d|\.\d)", count_text):
            problems.append("tasks_count missing an exact total in its quote, dropped")
            out["tasks_count"] = None
            quotes.pop("tasks_count", None)
    elif count is not None:
        problems.append(f"tasks_count {str(count)[:30]!r} is not a whole number, set to null")

    rel = row.get("release") if isinstance(row.get("release"), dict) else {}
    if not isinstance(row.get("release"), dict) and include != "unreadable":
        problems.append("release: missing, every fact set to not stated")

    def fact(key: str, allowed) -> str:
        value = _enum(rel.get(key), allowed, "not_stated", problems, f"release.{key}")
        if value != "not_stated" and key not in quotes:
            problems.append(f"release.{key} was {value!r} without a quote found in the text, set to not_stated")
            return "not_stated"
        return value

    tasks = fact("tasks", TASKS)
    tasks_url = rel.get("tasks_url")
    if tasks_url is not None:
        tasks_url = str(tasks_url).strip()
        if tasks == "not_stated" or not hay.has_url(tasks_url):
            if tasks != "not_stated":
                problems.append(f"release.tasks_url {clip(tasks_url, 80)!r} is not in the text that was read, dropped")
            tasks_url = None
    verifier = _enum_list(rel.get("verifier"), VERIFIER, problems, "release.verifier")
    verifier_note = _text(rel, "verifier_note", LIMITS["note"], problems)
    if verifier and "verifier" not in quotes:
        problems.append(f"release.verifier was {verifier} without a quote found in the text, emptied")
        verifier, verifier_note = [], None
    if not verifier:
        verifier_note = None
        quotes.pop("verifier", None)
    origin = _enum_list(rel.get("origin"), ORIGIN, problems, "release.origin")
    origin_note = _text(rel, "origin_note", LIMITS["note"], problems)
    reformed = rel.get("reformed_from")
    reformed = [clip(n, 60) for n in reformed if isinstance(n, str) and n.strip()][:6] if isinstance(reformed, list) else []
    if origin and "origin" not in quotes:
        problems.append(f"release.origin was {origin} without a quote found in the text, emptied")
        origin, origin_note = [], None
    if not origin:
        origin_note = None
        quotes.pop("origin", None)
    if "reformed" not in origin:
        reformed = []
    trajectories, oracle = fact("trajectories", TRAJECTORIES), fact("oracle", ORACLE)
    for key, value in (("tasks", tasks), ("trajectories", trajectories), ("oracle", oracle)):
        if value == "not_stated":
            quotes.pop(key, None)
    out["release"] = {"tasks": tasks, "tasks_url": tasks_url, "subsets": _subsets(rel.get("subsets"), problems),
                      "trajectories": trajectories, "oracle": oracle,
                      "verifier": verifier, "verifier_note": verifier_note,
                      "origin": origin, "origin_note": origin_note, "reformed_from": reformed}

    hf = row.get("harbor_format")
    if isinstance(hf, str):
        hf = {"value": hf}
    hf = hf if isinstance(hf, dict) else {}
    value = _enum(hf.get("value"), HARBOR, "not_stated", problems, "harbor_format.value")
    quote, url = hf.get("quote"), hf.get("url")
    if value != "not_stated" and not hay.has(quote):
        problems.append(f"harbor_format was {value!r} but its quote is not in the text that was read"
                        f"{': ' + repr(clip(quote, 70)) if quote else ''}, set to not_stated")
        value = "not_stated"
    if value == "not_stated":
        quote, url = None, None
    else:
        quote = clip(quote, LIMITS["quote"]) if len(quote) > LIMITS["quote"] else quote.strip()
        if url is not None and not hay.has_url(str(url)):
            problems.append(f"harbor_format.url {clip(url, 80)!r} is not in the text that was read, dropped")
            url = None
    out["harbor_format"] = {"value": value, "quote": quote, "url": url}

    def result(best):
        if best is None:
            return None
        if not isinstance(best, dict):
            problems.append("invalid score record")
            return None
        score, quote = _number(best.get("score")), best.get("quote")
        why = None
        if score is None or not math.isfinite(score):
            why = "its score is not a number"
        elif not isinstance(quote, str) or len(quote) > 1200 or not score_text.has(quote):
            why = "its quote is too long or absent from the source"
        else:
            numbers = score_numbers(quote)
            if score not in numbers:
                why = f"its quote does not contain the number {score}"
        if why:
            problems.append(f"score dropped: {why}")
            return None
        fields = result_fields(best, problems)
        n = fields["denominator"]
        supported = n in numbers or (fields["unit"] != "count" and n == out["tasks_count"])
        if best.get("denominator") is not None and (not n or not supported):
            problems.append("score denominator not supported by the quoted evidence")
            fields["scope"] = "unknown"
            n = None
        return {**fields, "score": score, "denominator": n, "model": _text(best, "model", 100, problems),
                "source": _enum(best.get("source"), RESULT_FIELDS["source"], "unknown", problems, "source"),
                "quote": quote.strip()}

    out["best_reported"] = result(row.get("best_reported"))
    others = row.get("other_results")
    if isinstance(others, list):
        out["other_results"] = [r for x in others[:8] if (r := result(x))]
    if row.get("relationship") in ("related", "unrelated", "uncertain"):
        out["relationship"] = row["relationship"]
    if row.get("identity_note"):
        out["identity_note"] = _text(row, "identity_note", 300, problems)
    edition = row.get("edition")
    if edition and isinstance(edition, dict):
        if (edition.get("kind") in EDITION_KINDS
                and isinstance(edition.get("name"), str) and edition["name"].strip()
                and score_text.has(edition.get("quote")) and len(edition["quote"]) <= 300):
            out["edition"] = {"name": clip(edition["name"], 80), "kind": edition["kind"],
                              "quote": edition["quote"].strip(), "source": edition.get("source"),
                              "change": _text(edition, "change", 240, problems)}
            if compared := _text(edition, "compared_to", 80, problems):
                out["edition"]["compared_to"] = compared
                for field in ("tasks", "environment", "grading"):
                    if edition.get(field) in ("same", "changed", "unknown"):
                        out["edition"][field] = edition[field]
        else:
            problems.append("edition without a supported name, kind or citation")
    out["quotes"] = quotes
    if sections is not None:
        out["evidence"] = {k: urls for k, urls in evidence.items() if k in quotes}

    for key in ("highlight", "why_not", "problem", "design"):
        found = CODES.search(out.get(key) or "")
        if found:
            problems.append(f"{key} uses an internal name or code ({found.group(0)}); kept as written")
    return out, problems


def is_good_profile(row: dict) -> bool:
    """Does a stored profile row carry a real answer (for `common.keep_good`)?"""
    return row.get("include") in ("yes", "no")


def is_good_screen(row: dict) -> bool:
    return isinstance(row.get("bench"), bool)
