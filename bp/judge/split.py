"""Lay a local batch out for a reading agent: one wrapped text file per benchmark.

    python3 -m bp.judge.split            # every unanswered batch in data/work/judge/profile

Writes data/work/judge/read/<batch>/{instructions.md, answer_shape.json, items.json, <id>.txt}.
Lines are wrapped at 400 characters so a file viewer shows all of them; the quote check ignores line breaks.
"""
from __future__ import annotations

import json
import textwrap
from pathlib import Path

from bp import common

SRC = common.WORK / "judge" / "profile"
OUT = common.WORK / "judge" / "read"


def main() -> int:
    names = []
    for path in sorted(SRC.glob("batch-*.json")):
        if path.name.endswith(".out.json") or path.with_name(path.stem + ".out.json").exists():
            continue
        batch = json.loads(path.read_text())
        folder = OUT / path.stem
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "instructions.md").write_text(batch["instructions"])
        (folder / "answer_shape.json").write_text(json.dumps(batch["output_schema"], indent=1, ensure_ascii=False))
        index = []
        for item in batch["items"]:
            lines = []
            for line in item["text"].split("\n"):
                lines += textwrap.wrap(line, 400, break_long_words=True, replace_whitespace=False, drop_whitespace=False) or [""]
            file = folder / f"{item['id']}.txt"
            file.write_text("\n".join(lines))
            index.append({"id": item["id"], "name": item["name"], "file": str(file), "lines": len(lines), "chars": len(item["text"])})
        (folder / "items.json").write_text(json.dumps(index, indent=1, ensure_ascii=False))
        names.append(path.stem)
    common.say(json.dumps(names))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
