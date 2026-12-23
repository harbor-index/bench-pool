"""External source rows, recorded decisions and score selection on a synthetic benchmark."""

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common, priority, scoring
from bp.judge import queue, release, scores
from bp.judge.reader import Reader
from tests.test_scoring import result

TODAY = dt.date(2026, 12, 1)


def fixture():
    bench = dict(id="demo", name="Demo", area=1, mode="agentic")
    child = dict(id="mini", name="Demo Lite", parent="demo", area=1)
    card = dict(model="Delta 5", published="2026-10-02", url="https://example.org/report", vendor="Lab")
    report = dict(id="report", card=card, checked="2026-11-30", sha256="xyz", cells=[
        dict(radar_id="d", label="Demo full, Agent A, default tools", header="Delta 5",
             value="83%", table=1, row=2, column=2)])
    reading = dict(report, prompt=release.VERSION, model="reader", results=[
        dict(radar_id="d", label="Demo full", model="Delta 5", value="84%", block="page-2",
             quote="Delta 5 with Agent A solved 84% on Demo full with standard tools.")])
    entry = dict(name="Demo", radar_id="d", cards=[card], metric="success rate", scores=[
        dict(model="Delta 5", source_id="r", url=card["url"], from_card=True,
             score=81, instrument="demo", protocol="Agent A, default tools, full set"),
        dict(model="Delta 5", url=card["url"], from_card=True, score=99, instrument="demo_lite")])
    board = dict(name="Demo", source="LLM Stats", url="https://example.org/board", description="Full-set percentage",
                 top=dict(model="tuned", score=98), scores=[
                     dict(model="tuned", score=98, protocol="trained on Demo"),
                     dict(model="general", score=80, url="https://example.org/run", protocol="Agent A on Demo full")])
    profile = dict(include="yes", read={"paper": True}, tasks_count=100, best_reported=result(12))
    return dict(benchmarks=[bench, child], by_id={"demo": bench, "mini": child}, profiles={"demo": profile},
                model_cards={"benchmarks": [entry]}, leaderboards={"benchmarks": [board]},
                release_reports=[report], release_readings=[reading], score_reviews={}, signals={}, harbor_status={})


def judgment(row):
    return dict(id=row["id"], metric="Joint pass", measure="task_success", unit="percent", scale=100,
                primary=True, scope="overall", direction="higher_is_better", agent="Agent A",
                protocol="default tools", reason="Reviewed the target and protocol.",
                setting="nonstandard" if row["model"] == "tuned" else "standard_agent")


class ExternalScores(unittest.TestCase):
    def test_existing_review_key_survives_response_format_change(self):
        st = fixture()
        key = "18fe7e852d0ba58f"  # Model card row in the original score review format.
        st["score_reviews"][key] = dict(fields={"reason": "Full evaluation."})
        mentions = priority.mentions(st, TODAY)
        (_, pending), = scores.batches(st, mentions, TODAY)
        self.assertCountEqual([r["score"] for r in pending.values()], [98, 80, 83, 84])
        scores.apply_reviews(st, mentions)
        card = next(r for r in mentions["demo"]["scores"] if r["score"] == 81)
        self.assertEqual((card["review_id"], card["reason"]), (key, "Full evaluation."))
        st["profiles"]["demo"]["tasks_count"] += 1
        (_, pending), = scores.batches(st, priority.mentions(st, TODAY), TODAY)
        self.assertEqual(len(pending), 5)

    def test_short_ids_bind_reordered_answers_without_copying_scores(self):
        raw = 0.601851851851852
        rows = {"first": dict(model="A", score=raw), "second": dict(model="B", score=raw)}

        def respond(system, request, **kwargs):
            self.assertNotIn("Copy id and numeric score", system)
            a, b = json.loads(request)["rows"]
            self.assertEqual([a["id"], b["id"]], ["A", "B"])
            self.assertEqual(a["score"], raw)
            return json.dumps({"results": [dict(judgment(b), scope="subset"),
                                           dict(judgment(a), score="0.60185")]})

        with patch.object(scores.api, "complete", respond):
            saved = scores.review(({"id": "demo"}, rows), Reader("scores", scores.SYSTEM))
        self.assertEqual(saved["second"]["scope"], "subset")
        self.assertEqual(saved["first"]["scope"], "overall")
        self.assertEqual({**rows["first"], **saved["first"]}["score"], raw)

    def test_duplicate_and_invalid_answers_are_diagnosed_per_row(self):
        rows = {k: dict(model=k, score=50) for k in "abcdef"}
        answers = [judgment(dict(id=ref, model="Example")) for ref in "ABCDE"]
        answers[1]["reason"] = " "
        answers[2]["primary"] = "true"
        answers[3]["scope"] = "unclear"
        answers.extend([dict(answers[0], scope="variant"), {"id": "unmatched"}])
        reader = Reader("scores", scores.SYSTEM, backfill=True)
        with patch.object(scores.api, "complete", return_value=json.dumps(answers)), patch.object(common, "warn") as warn:
            saved = scores.review(({"id": "demo"}, rows), reader)
        self.assertEqual(list(saved), ["e"])
        self.assertEqual(list(reader.deferred[0][1]), list("abcdf"))
        for reason in ("duplicate ID", "missing reason", "boolean primary", "invalid scope", "missing answer", "unknown ID"):
            self.assertIn(reason, str(warn.call_args_list))

    def test_misnumbered_batch_cannot_shift_judgments_to_other_rows(self):
        rows = {k: dict(model=k, score=50) for k in "abc"}
        answers = [judgment(dict(id=i, model="Example")) for i in range(len(rows))]
        reader = Reader("scores", scores.SYSTEM, backfill=True)
        with patch.object(scores.api, "complete", return_value=json.dumps(answers)), patch.object(common, "warn"):
            self.assertEqual(scores.review(({"id": "demo"}, rows), reader), {})
        self.assertEqual(reader.deferred[0][1], rows)
        with self.assertRaisesRegex(ValueError, "row IDs"):
            scores.parse_answers(json.dumps({"answers": answers}))

    def test_report_footnote_reaches_review_and_limits_the_score(self):
        st = fixture()
        item, = st["release_readings"][0]["results"]
        item.update(evidence=["page-2:1", "page-3:2"], quote="Delta 5 solved 84%.\nOnly 50 tasks were tested.")

        def respond(system, request, **kwargs):
            rows = json.loads(request)["rows"]
            source = next(row for row in rows if row["score"] == 84)
            self.assertEqual(source["quote"], item["quote"])
            self.assertEqual(source["evidence"], item["evidence"])
            return json.dumps({"results": [
                dict(judgment(row), scope="subset", reason="Only 50 of 100 tasks were tested.")
                if row == source else judgment(row) for row in rows
            ]})

        with patch.object(scores.api, "complete", respond):
            for batch in scores.batches(st, priority.mentions(st, TODAY), TODAY):
                for key, fields in scores.review(batch, Reader("scores", scores.SYSTEM)).items():
                    st["score_reviews"][key] = dict(fields=fields)
        after, = priority.compute(st, TODAY)
        self.assertEqual(after["score_pct"], 83)
        partial = next(row for row in after["score_evidence"] if row["score"] == 84)
        self.assertEqual(partial["excluded"], "subset")
        self.assertIn("50 of 100", partial["reason"])

    def test_report_uses_card_alias_but_not_another_editions_score(self):
        st = fixture()
        st["model_cards"]["benchmarks"][0].update(name="Official Demo Suite", aliases=["Demo"])
        pro = dict(id="pro", name="Demo Pro")
        st["benchmarks"].append(pro)
        st["by_id"]["pro"] = pro
        st["release_reports"][0]["cells"][0]["label"] = "Demo Pro"
        tables, readings = priority.report_rows(st, TODAY)
        self.assertEqual(tables["demo"][0]["scope"], "variant")
        self.assertEqual(readings["demo"][0]["value"], "84%")

    def test_daily_inputs_review_once_then_compete_with_paper(self):
        st = fixture()
        before, = priority.compute(st, TODAY)
        self.assertEqual(before["score_pct"], 12)
        calls = []

        def respond(system, request, **kwargs):
            self.assertIn((queue.PROMPTS / "results.md").read_text().strip(), system)
            rows = json.loads(request)["rows"]
            calls.append(rows)
            return json.dumps({"results": [judgment(row) for row in rows]})

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(scores.api, "complete", respond), \
                patch.object(scores.api, "model_name", return_value="mock"), \
                patch("sys.argv", ["scores", "--apply", "--state-dir", tmp]):
            self.assertEqual(scores.main(), 0)
            st["score_reviews"] = common.by_id(common.read_jsonl(Path(tmp) / "score_reviews.jsonl"))
            self.assertEqual(scores.main(), 0)
        self.assertEqual(len(calls), 1)
        self.assertCountEqual([r["score"] for r in calls[0]], [98, 80, 81, 83, 84])
        self.assertEqual(next(r["context"] for r in calls[0] if r["score"] == 80), "Full-set percentage")
        after, = priority.compute(st, TODAY)
        self.assertEqual(after["level"], before["level"])
        self.assertEqual(after["score_pct"], 84)
        self.assertEqual(after["best"]["source"], "release report")
        self.assertEqual(after["best"]["date"], "2026-10-02")
        by_score = {r["score"]: r for r in after["score_evidence"]}
        self.assertEqual(by_score[98]["excluded"], "nonstandard protocol")
        self.assertEqual(by_score[99]["excluded"], "variant")
        self.assertEqual(by_score[80]["url"], "https://example.org/run")
        self.assertEqual(by_score[80]["model"], "general")
        self.assertEqual(by_score[80]["pct"], 80)
        self.assertEqual(by_score[81]["pct"], 81)
        self.assertEqual(by_score[83]["pct"], 83)
        st["release_reports"][0]["last_error"] = "timeout"
        self.assertEqual(priority.compute(st, TODAY)[0]["score_pct"], 81)
        st["model_cards"]["benchmarks"][0]["scores"][0]["score"] = 85
        self.assertEqual(priority.compute(st, TODAY)[0]["score_pct"], 80)
        _, pending = next(scores.batches(st, priority.mentions(st, TODAY), TODAY))
        self.assertEqual([r["score"] for r in pending.values()], [85])

    def test_unsubstantiated_values_stay_out(self):
        raw = dict(score=82, model="M", source="leaderboard", url="https://example.org")
        answer = judgment(dict(raw, id="1"))
        for row, verdict in [(dict(raw, quote="M reached 8.2% on the full set"), answer),
                             (dict(raw, primary=False), answer),
                             (raw, dict(answer, unit="count", denominator=100, scale=100)),
                             (raw, dict(answer, scope="subset")), (raw, dict(answer, setting="unknown"))]:
            merged = {**row, **scores.decision(row, verdict), "review_id": "1"}
            self.assertIsNone(scoring.assess(merged, 100)[0])

    def test_shared_criteria(self):
        _, profile = queue.prompt("profile")
        self.assertIn((queue.PROMPTS / "results.md").read_text().strip(), profile)

    def test_generic_unit_keeps_source_and_uses_documented_fraction(self):
        row = dict(score=0.678, unit="score", source="leaderboard", model="M",
                   protocol="Fraction of tasks solved, 0 to 1", url="https://example.org/board")
        answer = dict(judgment(dict(row, id="a")), unit="fraction", scale=1)
        fields = scores.decision(row, answer)
        self.assertEqual(fields["raw_unit"], "score")
        self.assertEqual(fields["unit"], "fraction")
        self.assertAlmostEqual(scoring.assess({**row, **fields, "review_id": "a"}, 100)[0], 67.8)
        self.assertNotIn("unit", scores.decision(dict(row, unit="elo"), answer))

    def test_parallel_groups_save_successes_and_retry_only_failed_rows(self):
        st = fixture()
        cards = st["model_cards"]["benchmarks"][0]["scores"]
        cards.extend(dict(cards[0], model=f"Model {i}") for i in range(18))
        skip = "Model 3"

        def respond(system, request, **kwargs):
            return json.dumps([judgment(row) for row in json.loads(request)["rows"] if row["model"] != skip])

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(scores.api, "complete", respond), \
                patch.object(scores.api, "model_name", return_value="mock"):
            args = ["--apply", "--state-dir", tmp, "--workers", "2", "--all"]
            self.assertEqual(scores.main(args), 1)
            self.assertEqual(len(st["score_reviews"]), 22)
            skip = None
            self.assertEqual(scores.main(args), 0)
            self.assertEqual(len(common.read_jsonl(Path(tmp) / "score_reviews.jsonl")), 23)

    def test_backfill_retries_only_incomplete_answers_and_reuses_successes(self):
        st = fixture()
        calls = []

        def respond(system, request, **kwargs):
            rows = json.loads(request)["rows"]
            calls.append([r["score"] for r in rows])
            kwargs["details"].update(input=200, output=50)
            if len(calls) == 1:
                return json.dumps([dict(judgment(r), setting="unknown") if r["score"] != 80
                                   else dict(id=r["id"], reason="incomplete")
                                   for r in rows if r["score"] != 83])
            self.assertEqual(len(common.read_jsonl(path)), 3)
            return json.dumps([judgment(r) for r in rows])

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(common, "say") as log, \
                patch.object(scores.api, "complete", respond), patch.object(scores.api, "model_name", return_value="mock"):
            path = Path(tmp) / "score_reviews.jsonl"
            args = ["--state-dir", tmp, "--apply", "--all", "--backfill"]
            self.assertEqual(scores.main(args), 0)
            self.assertEqual(len(common.read_jsonl(path)), 5)
            self.assertIn("5/5 completed, 0 remaining", str(log.call_args_list))
            self.assertIn("tokens in=400 out=100", str(log.call_args_list))
            stats = json.loads(log.call_args.args[0].removeprefix("RESULT "))
            self.assertEqual(stats, dict(attempted=1, ok=1, failed=0, reviewed=5, queued=5, selected=5,
                                         remaining=0, waiting=0, incomplete=0))
            self.assertEqual(scores.main(args), 0)
        self.assertEqual(len(calls), 2)
        self.assertCountEqual(calls[1], [80, 83])

    def test_score_backfill_bounds_network_retries_and_stops_on_refusal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=fixture()), \
                patch.object(common, "today", return_value=TODAY), patch("time.sleep"), \
                patch.object(scores.api, "complete") as call, patch.object(scores.api, "model_name", return_value="mock"):
            args = ["--state-dir", tmp, "--apply", "--all", "--backfill"]
            call.side_effect = scores.api.CallError("timeout")
            self.assertEqual(scores.main(args), 1)
            self.assertEqual([c.kwargs["timeout"] for c in call.call_args_list], [240] * 3)
            self.assertEqual([c.kwargs["waits"] for c in call.call_args_list], [[], [], []])
            self.assertFalse((Path(tmp) / "score_reviews.jsonl").exists())
            call.reset_mock()
            call.side_effect = scores.api.CallError("HTTP 400", retryable=False)
            self.assertEqual(scores.main(args), 1)
            call.assert_called_once()
            call.reset_mock()
            call.side_effect = scores.api.Refused("quota")
            self.assertEqual(scores.main(args), 3)
            call.assert_called_once()

    def test_report_refresh_leaves_card_board_and_table_scores_alone(self):
        st = fixture()
        asked = []

        def respond(system, request, **kwargs):
            rows = json.loads(request)["rows"]
            asked.append([r["score"] for r in rows])
            return json.dumps([judgment(r) for r in rows])

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(scores.api, "complete", respond), \
                patch.object(scores.api, "model_name", return_value="mock"):
            args = ["--state-dir", tmp, "--apply", "--reports-only", "--all", "--backfill"]
            self.assertEqual(scores.main(args), 0)
            self.assertEqual(scores.main(args), 0)
            st["release_readings"][0]["results"][0]["quote"] += " Evaluated on all tasks."
            self.assertEqual(scores.main(args), 0)
        self.assertEqual(asked, [[84], [84]])
        self.assertEqual(len(st["score_reviews"]), 2)

    def test_missing_protocol_is_distinct_from_pending_review(self):
        row = dict(score=73, model="M", source="leaderboard", url="https://example.org")
        self.assertEqual(scoring.assess(row, 100), (None, "unreviewed"))
        fields = scores.decision(row, dict(judgment(dict(row, id="a")), setting="unknown"))
        self.assertEqual(scoring.assess({**row, **fields, "review_id": "a"}, 100),
                         (None, "incomplete evidence"))
