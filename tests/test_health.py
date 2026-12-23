"""Each health finding, from synthetic run records.

    python3 -m unittest discover -s tests -p "test_health.py"
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bp import check, health as H  # noqa: E402


def st(name, exit=0, **result):
    return {"stage": name, "exit": exit, "seconds": 1, "result": {"attempted": 1, "ok": 1, "failed": 0, **result}}


def run(run_id, stages=(), counts=None, partial=False):
    return {"run": run_id, "partial": partial, "stages": list(stages),
            "counts": counts or {"benchmarks": 1000, "profiles": 400, "signals": 900}}


def codes(findings, level=None):
    return [f["code"] for f in findings if level is None or f["level"] == level]


class ModelStage(unittest.TestCase):
    def test_2026_12_05_is_red(self):
        """0 of 80 screened, 0 of 57 judged, refused for lack of credit: the run must fail and say why."""
        rec = run("r", [
            {"stage": "screen", "exit": 3, "seconds": 4, "result": {"task": "screen", "attempted": 80, "ok": 0, "refused": 80, "failed": 0},
             "tail": "screen: the endpoint refused the call (402): insufficient credit balance"},
            {"stage": "profile", "exit": 3, "seconds": 5, "result": {"task": "profile", "attempted": 57, "ok": 0, "refused": 57}},
        ])
        found = H.model_findings(rec)
        self.assertEqual(codes(found, "error"), ["model_silent", "model_silent"])
        self.assertIn("screened 0 of the 80 it attempted: the model endpoint refused the calls for lack of credit", found[0]["text"])
        self.assertIn("judged 0 of the 57 it attempted", found[1]["text"])

    def test_no_answers_without_exit_3_is_red(self):
        found = H.model_findings(run("r", [st("profile", attempted=10, ok=0, failed=10)]))
        self.assertEqual(codes(found, "error"), ["model_silent"])
        self.assertIn("every answer failed", found[0]["text"])

    def test_unreadable_and_fixed_count_as_answers(self):
        self.assertEqual(H.model_findings(run("r", [st("profile", attempted=5, ok=0, fixed=2, unreadable=3)])), [])

    def test_nothing_due_is_fine(self):
        self.assertEqual(H.model_findings(run("r", [st("screen", attempted=0, ok=0)])), [])

    def test_skipped_model_is_fine(self):
        self.assertEqual(H.model_findings(run("r", [{"stage": "screen", "skipped": "skip-model"}])), [])

    def test_credit_running_out_midway_is_a_warning_with_the_real_count(self):
        rec = run("r", [{"stage": "profile", "exit": 3, "seconds": 9, "tail": "insufficient credit",
                         "result": {"attempted": 57, "ok": 40, "refused": 17}}])
        found = H.model_findings(rec)
        self.assertEqual(codes(found, "warning"), ["model_refused"])
        self.assertIn("judged 40 of the 57 it attempted, then stopped: the model endpoint refused the calls for lack of credit",
                      found[0]["text"])

    def test_some_refused_is_a_warning(self):
        found = H.model_findings(run("r", [st("profile", attempted=50, ok=40, refused=10)]))
        self.assertEqual(codes(found, "warning"), ["model_refused"])


class Counts(unittest.TestCase):
    def test_fall_over_two_percent(self):
        prev = run("p")
        found = H.count_findings({"benchmarks": 970, "profiles": 400, "signals": 890}, prev)
        self.assertEqual(codes(found, "error"), ["count_fell"])
        self.assertIn("benchmarks fell from 1,000 to 970", found[0]["text"])

    def test_small_fall_and_growth_are_fine(self):
        self.assertEqual(H.count_findings({"benchmarks": 985, "profiles": 410, "signals": 900}, run("p")), [])

    def test_missing_file(self):
        found = H.count_findings({"benchmarks": 1000, "profiles": None, "signals": 900}, run("p"))
        self.assertEqual(codes(found, "error"), ["count_fell"])


class Sources(unittest.TestCase):
    def rec(self, rid, arxiv):
        return run(rid, [st("collect-sources", connectors={"arxiv": {"fetched": arxiv, "written": arxiv, "failed": 0},
                                                            "github": {"fetched": 5, "written": 5, "failed": 0}}),
                         st("collect-radar", leaderboards={"entries": {"LLM Stats": 300}})])

    def test_three_zero_runs(self):
        found = H.source_findings(self.rec("c", 0), [self.rec("a", 0), self.rec("b", 0)])
        self.assertEqual(codes(found, "error"), ["source_silent"])
        self.assertIn("arxiv returned no records for 3 runs in a row", found[0]["text"])

    def test_two_zero_runs_are_fine(self):
        self.assertEqual(H.source_findings(self.rec("c", 0), [self.rec("a", 4), self.rec("b", 0)]), [])

    def test_radar_entries_count_as_a_source(self):
        self.assertEqual(H.source_counts(self.rec("a", 1))["LLM Stats"], 300)


class CheckSet(unittest.TestCase):
    def test_failed_case(self):
        found = H.check_findings(run("r", [st("check", exit=1, attempted=20, ok=19, failed=1, failed_cases=["deepswe-family"])]))
        self.assertEqual(codes(found, "error"), ["check_failed"])
        self.assertIn("deepswe-family", found[0]["text"])


class Export(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        for name in H.EXPORT_FILES:
            (self.out / name).write_text("x" * 1000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_complete_export_is_fine(self):
        self.assertEqual(H.export_findings(self.out, {"files": {"candidates.json": 1500}}), [])

    def test_missing_file(self):
        (self.out / "areas.json").unlink()
        self.assertEqual(codes(H.export_findings(self.out, None)), ["export_missing"])

    def test_half_size(self):
        found = H.export_findings(self.out, {"files": {"candidates.json": 2500}})
        self.assertEqual(codes(found, "error"), ["export_shrank"])
        self.assertIn("less than half of the 2,500 bytes", found[0]["text"])

    def test_arrivals_can_age_out_of_the_window(self):
        self.assertEqual(H.export_findings(self.out, {"files": {"new.json": 5000}}), [])

    def test_candidate_size_includes_on_demand_evidence(self):
        (self.out / "evidence-00.json").write_text("x" * 4000)
        self.assertEqual(H.export_findings(self.out, {"files": {"candidates.json": 5000}}), [])
        old = {"files": {"candidates.json": 1000, "evidence-00.json": 10000}}
        self.assertEqual(codes(H.export_findings(self.out, old)), ["export_shrank"])


class Stages(unittest.TestCase):
    def test_partial_sources_and_pending_rows_are_visible(self):
        record = run("a", [st("collect-boards", failed=2), st("collect-reports", feed_errors=1),
                           st("review-scores", queued=37, reviewed=15, waiting=21, incomplete=1)])
        findings = H.stage_findings(record, None)
        self.assertIn("boards_partial", codes(findings))
        self.assertIn("feed_partial", codes(findings))
        self.assertIn("15 reviewed, 21 outside the budget, 1 incomplete", H.summary_markdown(record, findings))

    def test_counter_dropped_to_zero_is_a_warning(self):
        prev = run("p", [st("collect-adapter", rows=120)])
        found = H.stage_findings(run("r", [st("collect-adapter", rows=0)]), prev)
        self.assertEqual(codes(found, "warning"), ["dropped_to_zero"])

    def test_collect_failure_is_a_warning(self):
        found = H.stage_findings(run("r", [st("collect-sources", exit=1, failures=["arXiv: 503"])]), None)
        self.assertEqual(codes(found), ["collect_failed"])
        self.assertEqual(codes(found, "error"), [])

    def test_stopped_run_is_an_error(self):
        rec = run("r", [st("link", exit=1)])
        rec["stopped"] = "link"
        self.assertEqual(codes(H.stage_findings(rec, None), "error"), ["stopped"])


class Main(unittest.TestCase):
    """The whole command: findings printed, record appended, summary written, exit code."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.state, self.out = base / "state", base / "v2"
        self.state.mkdir()
        self.out.mkdir()
        for name in ("benchmarks", "profiles", "signals"):
            (self.state / f"{name}.jsonl").write_text('{"id":"a"}\n' * 10)
        for name in H.EXPORT_FILES:
            (self.out / name).write_text("x" * 100)
        (self.out / "meta.json").write_text(json.dumps({"padding": "x" * 100}))
        (self.state / "runs.jsonl").write_text(json.dumps(run("2026-12-04T063000Z", counts={"benchmarks": 10, "profiles": 10, "signals": 10})) + "\n")
        self.meta = base / "prev_meta.json"
        self.meta.write_text(json.dumps({"files": {"candidates.json": 120}}))
        self.summary = base / "summary.md"

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, record):
        path = Path(self.tmp.name) / "run.json"
        path.write_text(json.dumps(record))
        buf = io.StringIO()
        old = os.environ.get("GITHUB_STEP_SUMMARY")
        os.environ["GITHUB_STEP_SUMMARY"] = str(self.summary)
        try:
            with contextlib.redirect_stdout(buf):
                code = H.main(["--state-dir", str(self.state), "--out-dir", str(self.out), "--record", str(path),
                               "--prev-meta", str(self.meta)])
        finally:
            if old is None:
                os.environ.pop("GITHUB_STEP_SUMMARY")
            else:
                os.environ["GITHUB_STEP_SUMMARY"] = old
        return code, buf.getvalue()

    def test_healthy_run_passes_and_is_appended(self):
        code, out = self.call(run("2026-12-05T063000Z", [st("collect-adapter", rows=7)]))
        self.assertEqual(code, 0, out)
        runs = [json.loads(line) for line in (self.state / "runs.jsonl").read_text().splitlines()]
        self.assertEqual([r["run"] for r in runs], ["2026-12-04T063000Z", "2026-12-05T063000Z"])
        self.assertEqual(runs[-1]["findings"], [])
        self.assertIn("No findings", self.summary.read_text())

    def test_meta_points_to_current_completed_export(self):
        meta = self.out / "meta.json"
        meta.write_text(json.dumps({"snapshot_id":"abc","last_run":{"run":"previous"},"padding":"x"*100}))
        self.call(run("current", [st("export", candidates=10), st("check")]))
        result = json.loads(meta.read_text())
        self.assertEqual(result["last_run"]["run"],"current")
        self.assertEqual(result["snapshot_id"],"abc")

    def test_partial_reads_can_publish_but_a_truncated_index_cannot(self):
        steps = [st("collect-sources", exit=1), st("export", candidates=10), st("check")]
        _, output = self.call(run("today", steps))
        self.assertTrue(json.loads(output.split("RESULT ")[-1])["publishable"])
        (self.state / "benchmarks.jsonl").write_text('{"id":"a"}\n')
        _, output = self.call(run("tomorrow", steps))
        self.assertFalse(json.loads(output.split("RESULT ")[-1])["publishable"])

    def test_publishing_requires_a_successful_check(self):
        for check in ([], [st("check", exit=1, failed=1)], [dict(stage="check", exit=2, result=None)],
                      [st("check", attempted=0, ok=0)]):
            with self.subTest(check=check):
                code, output = self.call(run("today", [st("export"), *check]))
                self.assertEqual(code, 1)
                self.assertFalse(json.loads(output.split("RESULT ")[-1])["publishable"])

    def test_standalone_check_requires_a_passing_case(self):
        cases = self.state / "cases.json"
        cases.write_text('{"cases":[]}')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(["--state-dir", str(self.state), "--checkset", str(cases)]), 1)

    def test_refused_run_fails(self):
        rec = run("2026-12-05T063000Z", [st("screen", exit=3, attempted=80, ok=0, refused=80)])
        code, out = self.call(rec)
        self.assertEqual(code, 1)
        self.assertIn("ERROR: The screen stage screened 0 of the 80 it attempted", out)
        self.assertIn("**ERROR**", self.summary.read_text())
        last = json.loads((self.state / "runs.jsonl").read_text().splitlines()[-1])
        self.assertEqual(codes(last["findings"]), ["model_silent"])

    def test_warnings_do_not_fail(self):
        code, out = self.call(run("2026-12-05T063000Z", [st("collect-sources", exit=1)]))
        self.assertEqual(code, 0, out)
        self.assertIn("WARNING:", out)


if __name__ == "__main__":
    unittest.main()
