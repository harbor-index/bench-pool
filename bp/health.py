"""Stage 9, health: plain-sentence findings about this run, and the exit code that makes a bad run red.

Reads  this run's record (written by bp.daily), the earlier lines of data/state/runs.jsonl,
       the export in web/data/v2/ and the previous export's meta.json (git HEAD)
Writes data/state/runs.jsonl (this run's record with its findings appended), $GITHUB_STEP_SUMMARY

    python3 -m bp health --record data/work/logs/<run>/run.json
    python3 -m bp health                      # no run record: checks the state and the export only

Errors (exit 1): a model stage that answered none of what it attempted; benchmarks, profiles or
signals fell by more than 2%; a source with no records three runs in a row; a failed check-set case;
an export file missing or less than half its previous size; a missing stage result or empty direct leaderboard catalogue.
Warnings (exit 0): partial reads, retained cached sources and counters that dropped to zero.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from . import common, export as site_export

FALL_SHARE = 0.02           # a count that should only grow may fall this much before it is an error
SILENT_RUNS = 3             # a source with zero records this many runs in a row is an error
MODEL_STAGES = {"screen": "screened", "profile": "judged", "read-reports": "read", "review-scores": "reviewed", "verify": "ok"}
GROWING = ("benchmarks", "profiles", "signals")
EXPORT_FILES = ("candidates.json", "areas.json", "adapter.json", "new.json", "index.json", "meta.json")
CREDIT_WORDS = ("credit", "insufficient", "quota", "402", "payment required", "balance", "billing")
WATCHED = ("rows", "prs", "registry", "hub", "benchmarks", "top level", "candidates", "index")   # counters seen in RESULT lines


def finding(level: str, code: str, text: str) -> dict:
    return {"level": level, "code": code, "text": text}


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


# ------------------------------------------------------------------ what the run produced

def count_state(state: Path) -> dict:
    def lines(name):
        parts = common.jsonl_parts(state / name)
        if parts:
            total = 0
            for part in parts:
                with part.open("rb") as stream:
                    total += sum(1 for line in stream if line.strip())
            return total
    return {k: lines(f"{k}.jsonl") for k in GROWING}


def stage(record: dict, name: str) -> dict | None:
    for s in record.get("stages") or []:
        if s.get("stage") == name:
            return s
    return None


def source_counts(record: dict) -> dict[str, int]:
    """Records per source, from any stage result that reports them: `connectors` (bp.collect.sources, its
    `fetched` count), radar's leaderboard `entries` per source, or a plain `sources` map of counts."""
    out: dict[str, int] = {}
    for s in record.get("stages") or []:
        res = s.get("result") or {}
        for name, value in (res.get("sources") or {}).items() if isinstance(res.get("sources"), dict) else []:
            if isinstance(value, dict):
                value = next((value[k] for k in ("records", "count", "rows", "found", "ok") if isinstance(value.get(k), int)), None)
            if isinstance(value, int) and not isinstance(value, bool):
                out[name] = out.get(name, 0) + value
        for name, stat in (res.get("connectors") or {}).items() if isinstance(res.get("connectors"), dict) else []:
            value = stat.get("fetched") if isinstance(stat, dict) else None      # bp.collect.sources
            if isinstance(value, int) and not isinstance(value, bool):
                out[name] = out.get(name, 0) + value
        entries = (res.get("leaderboards") or {}).get("entries") if isinstance(res.get("leaderboards"), dict) else None
        if isinstance(entries, dict):
            for name, value in entries.items():
                if isinstance(value, int):
                    out[name] = out.get(name, 0) + value
    return out


# ------------------------------------------------------------------ the findings

def model_findings(record: dict) -> list[dict]:
    out = []
    for name, verb in MODEL_STAGES.items():
        s = stage(record, name)
        if not s or s.get("skipped"):
            continue
        res = s.get("result") or {}
        attempted = res.get("attempted") or 0
        ok = (res.get("ok") or 0) + (res.get("fixed") or 0)
        if name == "review-scores":
            # A partially completed batch still saves valid decisions.
            attempted, ok = res.get("selected", attempted), res.get("reviewed", ok)
        refused = res.get("refused") or 0
        unavailable = s.get("exit") == 3
        words = [v for v in res.values() if isinstance(v, str)] + [str(v) for v in res.get("failures") or []]
        text = " ".join(words + [str(s.get("tail") or "")]).lower()      # text only: a count of 402 is not a refusal
        if any(w in text for w in CREDIT_WORDS):
            why = "the model endpoint refused the calls for lack of credit"
        elif refused:
            why = f"the model endpoint refused {plural(refused, 'call')}"
        elif unavailable:
            why = "the model endpoint was unavailable (exit code 3)"
        else:
            why = "every answer failed"
        if ok == 0 and (attempted > 0 or s.get("exit") or res.get("failed")):
            out.append(finding("error", "model_silent",
                               f"The {name} stage {verb} 0 of the {attempted:,} it attempted: {why}." if attempted else
                               f"The {name} stage answered nothing: {why}."))
        elif refused or unavailable:          # some answers, then the endpoint stopped: the rest waits for the next run
            out.append(finding("warning", "model_refused",
                               f"The {name} stage {verb} {ok:,} of the {attempted:,} it attempted, then stopped: {why}."))
    return out


def stage_findings(record: dict, previous: dict | None) -> list[dict]:
    out = []
    if record.get("stopped"):
        s = stage(record, record["stopped"]) or {}
        out.append(finding("error", "stopped", f"The run stopped at {record['stopped']} (exit code {s.get('exit')}); the stages after it did not run."))
    for s in record.get("stages") or []:
        name = s.get("stage", "")
        if s.get("skipped"):
            continue
        result = s.get("result")
        if not result:
            out.append(finding("error", "no_result", f"{name} printed no usable RESULT (exit code {s.get('exit')})."))
            continue
        if name == "collect-boards" and not result.get("boards"):
            out.append(finding("error", "boards_empty", "No direct leaderboard data was collected or retained."))
            continue
        if name.startswith("collect") and s.get("exit") not in (0, None):
            detail = "; ".join(str(f) for f in (result.get("failures") or [])[:2])
            out.append(finding("warning", "collect_failed",
                               f"{name} failed (exit code {s['exit']}){': ' + detail if detail else ''}; the other sources were used."))
        if missing := result.get("missing_sources"):
            out.append(finding("warning", "source_pending", f"{name}: {missing} reviews await original sources."))
        if name == "verify" and s.get("exit"):
            out.append(finding("warning", "verification_incomplete", "Some research assessments are still pending."))
        if name == "link" and result.get("scan_errors"):
            out.append(finding("warning", "scans_partial", f"{result['scan_errors']} repository scans failed."))
        if name == "links" and (s.get("exit") or result.get("failed") or (result.get("papers") or {}).get("incomplete")):
            out.append(finding("warning", "links_partial", "Some source lookups or paper checks failed."))
        if name == "signals" and (s.get("exit") or result.get("failed")):
            detail = " ".join(result.get("problems", []))
            out.append(finding("warning", "signals_partial",
                               f"Signals incomplete for {result.get('failed', 'unknown')} benchmarks. {detail}".strip()))
        if name in ("profile", "screen") and (result.get("failed") or result.get("rejected") or result.get("source_errors")):
            out.append(finding("warning", "judge_partial",
                               f"{name}: {result.get('failed', 0)} failed, {result.get('rejected', 0)} rejected, "
                               f"{result.get('source_errors', 0)} incomplete source refreshes."))
        if name == "review-scores" and (s.get("exit") or result.get("incomplete")):
            out.append(finding("warning", "scores_partial", "Some external scores are still pending review."))
        if name == "review-scores" and result.get("unresolved"):
            out.append(finding("warning", "scores_unresolved",
                               f"{result['unresolved']} reported results could not be linked to their source values."))
        if name == "collect-evidence" and (s.get("exit") or result.get("missed")):
            out.append(finding("warning", "evidence_partial", "Some result sources could not be refreshed."))
        if name == "read-reports" and (s.get("exit") or result.get("chart_warnings") or result.get("missing")):
            out.append(finding("warning", "read_partial", "Some release evidence was unavailable. Check the report reading log."))
        if name == "collect-reports" and result.get("failed"):
            out.append(finding("warning", "report_partial", "Some model reports were unavailable. See release_reports.jsonl."))
        if name == "collect-boards" and not s.get("exit") and result.get("failed"):
            out.append(finding("warning", "boards_partial",
                               f"{result['failed']} leaderboard checks failed. See boards.json for URLs and last good dates."))
        if name == "collect-reports" and result.get("feed_errors"):
            out.append(finding("warning", "feed_partial", "Some first-party release sources were unavailable."))
        if name == "collect-sources":
            for key, stat in site_export.run_summary({"stages":[s]})["connectors"].items():
                if stat["state"] != "ok":
                    out.append(finding("warning", "source_partial", f"{key}: {stat['state']} coverage."))
        if previous:
            before = (stage(previous, name) or {}).get("result") or {}
            for key in WATCHED:
                cur, old = s["result"].get(key), before.get(key)
                if isinstance(cur, int) and isinstance(old, int) and old > 0 and cur == 0:
                    out.append(finding("warning", "dropped_to_zero", f"{name}: {key} dropped from {old:,} to 0."))
    return out


def count_findings(counts: dict, previous: dict | None) -> list[dict]:
    out = []
    before = (previous or {}).get("counts") or {}
    for key in GROWING:
        cur, old = counts.get(key), before.get(key)
        if not isinstance(old, int) or old <= 0:
            continue
        if cur is None:
            out.append(finding("error", "count_fell", f"{key}.jsonl is missing; the previous run had {old:,} lines."))
        elif cur < old * (1 - FALL_SHARE):
            out.append(finding("error", "count_fell",
                               f"The number of {key} fell from {old:,} to {cur:,} ({(cur - old) / old:+.0%}); it should only grow."))
        elif cur == 0:
            out.append(finding("warning", "dropped_to_zero", f"{key} dropped to 0."))
    return out


def source_findings(record: dict, previous_runs: list[dict]) -> list[dict]:
    recent = [source_counts(r) for r in [*previous_runs[-(SILENT_RUNS - 1):], record]]
    if len(recent) < SILENT_RUNS:
        return []
    out = []
    for name in sorted(recent[-1]):
        if all(name in c and c[name] == 0 for c in recent):
            out.append(finding("error", "source_silent", f"{name} returned no records for {SILENT_RUNS} runs in a row."))
    return out


def check_findings(record: dict) -> list[dict]:
    s = stage(record, "check") or {}
    res = s.get("result") or {}
    if res.get("failed"):
        cases = ", ".join(res.get("failed_cases") or [])
        return [finding("error", "check_failed", f"{plural(res['failed'], 'check-set case')} failed{': ' + cases if cases else ''}.")]
    if (stage(record, "export") or {}).get("exit") == 0 and (s.get("exit") != 0 or not res.get("ok")):
        return [finding("error", "check_failed", "The exported data has no successful check-set result.")]
    return []


def board_count(meta: dict | None) -> int:
    direct = (meta or {}).get("sources", {}).get("direct", {})
    return sum(source["boards"] for source in direct.values())


def export_findings(out_dir: Path, prev_meta: dict | None) -> list[dict]:
    out = []
    old_sizes = (prev_meta or {}).get("files") or {}
    for name in EXPORT_FILES:
        path = out_dir / name
        if not path.exists() or path.stat().st_size == 0:
            out.append(finding("error", "export_missing", f"The export file {name} is missing or empty."))
            continue
        if name == "new.json":  # A rolling arrival window can empty when a large intake ages out.
            continue
        size, old = path.stat().st_size, old_sizes.get(name)
        if name == "candidates.json" and old:
            size += sum(p.stat().st_size for p in out_dir.glob("evidence-*.json"))
            old += sum(v for k, v in old_sizes.items() if k.startswith("evidence-"))
        if isinstance(old, int) and old > 0 and size < old / 2:
            out.append(finding("error", "export_shrank",
                               f"The export file {name} is {size:,} bytes, less than half of the {old:,} bytes in the previous export."))
    return out


def previous_meta(out_dir: Path, override: Path | None) -> dict | None:
    if override:
        return common.read_json(override)
    try:
        rel = out_dir.resolve().relative_to(common.ROOT) / "meta.json"
    except ValueError:
        return None
    try:
        text = subprocess.run(["git", "show", f"HEAD:{rel.as_posix()}"], cwd=common.ROOT, capture_output=True,
                              text=True, timeout=30).stdout
        return json.loads(text) if text.strip() else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def assess(record: dict, previous_runs: list[dict], counts: dict, out_dir: Path, prev_meta: dict | None) -> list[dict]:
    """Every finding for this run. `previous_runs` are earlier complete runs, oldest first."""
    previous = previous_runs[-1] if previous_runs else None
    findings = model_findings(record)
    findings += stage_findings(record, previous)
    findings += count_findings(counts, previous)
    findings += source_findings(record, previous_runs)
    findings += check_findings(record)
    findings += export_findings(out_dir, prev_meta)
    # Resumes and report upgrades may reuse boards without collecting them again.
    expected = ((stage(record, "collect-boards") or {}).get("result") or {}).get("boards")
    if not record.get("stages") or (stage(record, "export") or {}).get("exit") == 0:
        try:
            exported = board_count(common.read_json(out_dir / "meta.json"))
        except (ValueError, TypeError, KeyError, AttributeError):
            findings.append(finding("error", "export_invalid", "Cannot read the leaderboard counts from meta.json."))
            return findings
        if expected and exported != expected:
            findings.append(finding("error", "boards_mismatch", f"Collected {expected} direct leaderboards but exported {exported}."))
        elif not expected and not exported and board_count(prev_meta):
            findings.append(finding("error", "boards_empty", "The export lost all previously published direct leaderboards."))
    return findings


def summary_markdown(record: dict, findings: list[dict]) -> str:
    lines = [f"## bench-pool health, run {record.get('run')}", ""]
    if not findings:
        lines.append("No findings: the run looks healthy.")
    for f in findings:
        lines.append(f"- **{f['level'].upper()}** {f['text']}")
    lines += ["", "| stage | exit | seconds | attempted | ok | failed |", "|---|---|---|---|---|---|"]
    for s in record.get("stages") or []:
        r = s.get("result") or {}
        lines.append(f"| {s.get('stage')} | {'skipped' if s.get('skipped') else s.get('exit')} | {s.get('seconds', '')} | "
                     f"{r.get('attempted', '')} | {r.get('ok', '')} | {r.get('failed', '')} |")
    for name, label in (("profile", "Profiles"), ("read-reports", "Reports"), ("review-scores", "Score rows"), ("verify", "Research assessments")):
        result = (stage(record, name) or {}).get("result") or {}
        if "queued" not in result:
            continue
        if name == "review-scores":
            detail = f'{result["reviewed"]} reviewed, {result["waiting"]} outside the budget, {result["incomplete"]} incomplete'
        elif name == "verify":
            detail = f'{result["ok"]} assessed, {result["failed"]} failed'
        elif name == "profile":
            detail = f'{result["selected"]} selected, {result["waiting"]} outside the budget'
        else:
            detail = f'{result["waiting"]} still pending'
        lines.append(f"\n{label} queued at start: {result['queued']} ({detail}).")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="bp health", description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", type=Path, default=common.STATE)
    parser.add_argument("--out-dir", type=Path, default=common.WEB_DATA, help="the export to check")
    parser.add_argument("--record", type=Path, help="this run's record, as written by bp.daily")
    parser.add_argument("--prev-meta", type=Path, help="the previous export's meta.json (default: git HEAD)")
    parser.add_argument("--no-append", action="store_true", help="do not append the record to runs.jsonl")
    args = parser.parse_args(argv)

    record = common.read_json(args.record) if args.record else None
    standalone = record is None
    if standalone:
        record = {"run": common.now().replace(":", ""), "started": common.now(), "partial": True, "stages": []}
    runs_path = args.state_dir / "runs.jsonl"
    runs = [r for r in common.read_jsonl(runs_path) if r.get("run") != record.get("run")]
    sample = record.get("options", {}).get("sample")
    previous_runs = [] if sample else sorted((r for r in runs if not r.get("partial")), key=lambda r: r.get("run", ""))
    baseline = None if sample else previous_meta(args.out_dir, args.prev_meta)
    counts = count_state(args.state_dir)
    findings = assess(record, previous_runs, counts, args.out_dir, baseline)

    record = {**record, "counts": counts, "findings": findings}
    record.setdefault("ended", common.now())
    errors = [f for f in findings if f["level"] == "error"]
    # The workflow uses this flag even when the pipeline exits with an error.
    exported = stage(record, "export") or {}
    publishable = exported.get("exit") == 0 and not errors and not sample
    for f in findings:
        common.say(f"{f['level'].upper()}: {f['text']}")
    if not findings:
        common.say("healthy: no findings")
    if not args.no_append and not standalone:
        common.write_jsonl(runs_path, [*runs, record], key="run")
        path = args.out_dir / "meta.json"
        if publishable:
            meta = common.read_json(path)
            meta["last_run"] = site_export.run_summary(record)
            common.write_json(path, meta, indent=None)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(summary_markdown(record, findings))
    common.say("RESULT " + json.dumps({"attempted": 1, "ok": 0 if errors else 1, "failed": 1 if errors else 0,
                                       "errors": len(errors), "warnings": len(findings) - len(errors), "counts": counts,
                                       "publishable": publishable}))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
