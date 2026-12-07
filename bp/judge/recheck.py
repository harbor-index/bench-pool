"""Second look at "not stated": find places in the text that was read which may say the fact after all.

    python3 -m bp.judge.recheck                    # every profile whose batch is in data/work/judge/profile/done
    python3 -m bp.judge.recheck --out flags.json

For each recorded "not_stated" (tasks, verifier, origin, oracle, trajectories) it searches the same text
the judge had for wording or file names that usually state that fact, and prints the passages. It decides
nothing: a person or a stronger model reads the passages and corrects the profile where the judge missed it.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from bp import common

DONE = common.WORK / "judge" / "profile" / "done"

SIGNS = {
    "tasks": r"huggingface\.co/datasets/[\w.\-]+/[\w.\-]+|(?:publicly|openly|freely) (?:available|released|accessible)|we (?:release|open-source|publish|make)\b[^.]{0,80}\b(?:benchmark|dataset|tasks|data|code)|(?:dataset|benchmark|data|tasks) (?:is|are) (?:available|released|hosted)|(?:held[- ]out|private|hidden) (?:test )?set|not (?:yet )?(?:publicly )?released|(?:^|\n)\s*(?:tasks|data|dataset|datasets|benchmark|problems)/",
    "verifier": r"unit tests?|test cases?|test suite|exact match|LLM[- ](?:as[- ]a[- ])?judge|judge model|graded by|rubric|human (?:evaluat|annotat|grad)|accuracy is computed|scor(?:ed|ing) (?:by|with|using)|checker|verif(?:ier|ied by)|(?:^|\n)\s*tests?/",
    "origin": r"(?:collected|sourced|scraped|curated|drawn|derived) from|written by|authored by|annotated by|domain experts?|crowd[- ]?(?:sourced|workers)|synthetic(?:ally)? generated|generated (?:by|using|with)|built (?:on|from)|based on (?:the )?[A-Z][\w\-]+",
    "oracle": r"reference solutions?|oracle|gold(?:en)? (?:patch|answer|solution|label)|ground[- ]truth|canonical solution|solution\.(?:py|sh)|(?:^|\n)\s*solutions?/",
    "trajectories": r"trajector(?:y|ies)|transcripts?|run logs|rollouts?",
}


def not_stated(profile: dict) -> list[str]:
    rel = profile.get("release") or {}
    out = [k for k in ("tasks", "oracle", "trajectories") if rel.get(k) == "not_stated"]
    out += [k for k in ("verifier", "origin") if not rel.get(k)]
    return out


def passages(text: str, pattern: str, limit: int = 4) -> list[str]:
    seen, out = set(), []
    for m in re.finditer(pattern, text, re.I):
        a, b = max(0, m.start() - 140), min(len(text), m.end() + 180)
        if any(abs(a - s) < 300 for s in seen):
            continue
        seen.add(a)
        out.append(re.sub(r"\s+", " ", text[a:b]).strip())
        if len(out) >= limit:
            break
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bp.judge.recheck", description=__doc__.splitlines()[0])
    ap.add_argument("--state-dir", type=Path, default=common.STATE)
    ap.add_argument("--done-dir", type=Path, default=DONE)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--ids", default="")
    ap.add_argument("--model", help="Only check profiles saved under this judge model.")
    args = ap.parse_args(argv)
    want = set(args.ids.replace(",", " ").split())
    pending = {
        (prof["id"], prof["input"]): prof
        for prof in common.read_jsonl(args.state_dir / "profiles.jsonl")
        if prof.get("include") in ("yes", "no") and prof.get("input")
        and (not want or prof["id"] in want)
        and (not args.model or (prof.get("judged_by") or {}).get("model") == args.model)
    }
    flags, counts = [], {"profiles": 0, "not_stated": 0, "flagged": 0}
    for path in sorted(args.done_dir.glob("batch-*.json")):
        if path.name.endswith(".out.json"):
            continue
        for item in json.loads(path.read_text()).get("items", []):
            prof = pending.pop((item["id"], item.get("input")), None)
            if prof is None:
                continue
            counts["profiles"] += 1
            for key in not_stated(prof):
                counts["not_stated"] += 1
                found = passages(item["text"], SIGNS[key])
                if found:
                    counts["flagged"] += 1
                    flags.append({"id": prof["id"], "fact": key, "passages": found})
    counts["missing_packet"] = len(pending)
    flags.sort(key=lambda flag: (flag["id"], flag["fact"]))
    if args.out:
        common.write_json(args.out, flags)
    else:
        for f in flags:
            common.say(f"{f['id']} {f['fact']}:")
            for p in f["passages"]:
                common.say(f"    … {p} …")
    common.say("RESULT " + json.dumps(counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
