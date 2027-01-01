import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import priority, scoring
from bp.judge import records, scores
from tests.test_judge import PAPER


def result(score=89, **changes):
    row = dict(metric="Joint pass", measure="task_success", score=score, scale=100, unit="percent",
               scope="overall", primary=True, direction="higher_is_better", setting="standard_agent",
               agent="Agent A", model="Model A", protocol="default tools", source="paper",
               reason="The complete test set.", quote=f"Agent A solved {score}% of the evaluation.", url="https://example.org/paper")
    return {**row, **changes}


class Evidence(unittest.TestCase):
    def test_literal_percent_is_not_a_fraction(self):
        docs = records.passages({"s1": dict(kind="paper", url="source", text="Pass rate 0.8%")})
        _, values = records.numbered(docs)
        row = scores.publication(result(value_id="n1", unit="fraction"), docs, values)
        self.assertEqual((row["raw_value"], row["unit"]), ("0.8%", "percent"))
        self.assertEqual(scoring.assess(row, None), (None, "conflicting unit"))

    def test_release_dates_match_exact_labels_and_preserve_uncertainty(self):
        today = dt.date(2026, 1, 1)
        row = dict(model="A full", org="Lab", url="board", model_released="2025-01-01")
        boards = [{"scores": [row, dict(row, model="A FULL"), dict(row, model="A", model_released="2028-01-01"),
                              dict(row, model="B"), dict(row, model="b", model_released="2025-02-01")]}]
        self.assertEqual(scoring.model_dates(boards, today), {"a full": ("2025-01-01", "lab", "board")})
        st = {"profiles": {}, "leaderboards": {"benchmarks": boards}}
        runs = [result(model="A full"), result(model="A"), result(model="A full", org="Elsewhere"),
                result(model="A full", model_released="2024-01-01")]
        with patch.object(scores, "apply_reviews", return_value=set()):
            priority.prepare_scores(st, {"x": {"scores": runs}}, today)
        self.assertEqual([r.get("model_released") for r in runs], ["2025-01-01", None, None, "2024-01-01"])
        self.assertEqual(runs[0]["release_source"], "board")
        self.assertNotIn("date", runs[0])

    def test_coverage_is_scoped_to_verified_main_results(self):
        run = result(population="main", model="Alpha")
        newer = dict(run, model="Beta", measure="rating", model_released="2026-02-01")
        rows = [run, dict(run, model="ALPHA"), newer, dict(newer, model="Gamma", scope="subset"),
                dict(newer, model="Delta", population="different"), dict(newer, model="E", setting="unknown")]
        best, evidence = scoring.select(rows, None, populations={"main": {"name": "Test"}})
        self.assertEqual(best["model"], "Alpha")
        stats = scoring.coverage(evidence)
        self.assertEqual((stats["labels"], stats["dated"]), (2, 1))
        self.assertEqual(stats["releases"][0]["model"], "Beta")
        self.assertEqual(scoring.coverage(evidence[3:]), {"labels": 0, "subsets": 1, "unresolved": 1})
        self.assertIsNone(scoring.follow_up([dict(run, population=None, edition_id="another",
                                                  excluded="incomplete evidence")], None))

    def test_qualified_cell_requires_matching_passage(self):
        values = {"n9": ("s1.3", "71")}
        for label in ("n9", "s1.3:n9", "s1.3.n9"):
            self.assertEqual(records.selected({"cell": label}, "cell", values), ("s1.3", "71"))
        with self.assertRaisesRegex(ValueError, "unknown cell"):
            records.selected({"cell": "s1.2.n9"}, "cell", values)

    def test_success_on_distinct_parts_does_not_compete_for_a_single_maximum(self):
        rows = [result(92, metric="Detection", population="main", refs=["s1.1"]),
                result(15, metric="Localization", population="main", refs=["s1.1"])]
        sources = {"s1": {"passages": {"s1.1": "We score detection and localization independently."}}}

        def read(label, message, parse, **kwargs):
            ids = json.loads(message)["rows"]
            self.assertEqual(len(ids), 2)
            return parse(json.dumps({k: dict(scope="overall", measure="other", reason="One part only.")
                                     for k in ids}))

        with patch("bp.judge.scores.Reader.ask", side_effect=read) as ask:
            scores.resolve_scope(rows[:1], {}, sources, scores.Reader, "sample", {})
            ask.assert_not_called()
            scores.resolve_scope(rows, {}, sources, scores.Reader, "sample", {"request_id": "sample"})
        best, evidence = scoring.select(rows, 100, populations={"main": {"name": "All events"}})
        self.assertIsNone(best)
        self.assertEqual([r["score"] for r in scoring.reported(evidence)], [92, 15])

    def test_board_leaders_keep_the_individual_source_link(self):
        row = result(20, source="leaderboard", context_url="board", measure="other", population="main")
        _, evidence = scoring.select([row, dict(row, score=80, url="run-2"), dict(row, context_url="another")],
                                     None, populations={"main": {"name": "Main"}})
        self.assertEqual([(r["score"], r["url"]) for r in scoring.reported(evidence)], [(80, "run-2"), (20, row["url"])])

    def test_highest_latest_and_recent_model_are_distinct(self):
        rows = [result(95, date="2024-04-01", model_released="2024-03-01"),
                result(81, date="2026-02-01", model_released="2025-03-01"),
                result(84, model_released="2026-05-01"),
                result(100, date="2026-06-01", scope="subset"),
                result(71, observed="2026-06-19", model_released="2030-12-20")]
        best, evidence = scoring.select(rows, None, today=dt.date(2026, 7, 1))
        rec = scoring.recent(evidence, best)
        self.assertEqual((best["score"], rec["latest_result"]["score"], rec["latest_model"]["score"]), (95, 81, 84))
        self.assertNotIn("date", rec["latest_model"])
        self.assertEqual(list(scoring.recent(evidence[:2], best)), ["latest_result"])

    def test_a_record_without_a_model_cannot_be_queued_for_review(self):
        self.assertEqual(scoring.assess(result(measure=None, model=""), None)[1], "incomplete evidence")
        self.assertEqual(scoring.assess(result(measure=None), None)[1], "unreviewed")

    def test_native_units_and_partial_results(self):
        rows = [
            result(0.989, metric="FSER", unit="fraction", scale=1, measure="error", direction="lower_is_better"),
            result(0.123, metric="Brier score", unit="native", scale=1, measure="loss"),
            result(2116, metric="Elo", unit="native", scale=None, measure="rating"),
            result(48, version="Lite", scope="subset", denominator=100),
            result(2, unit="count", scale=2, scope="subset", denominator=2),
            result(100, scope="variant"), result(100, setting="nonstandard"), result(97, setting="unknown"),
            result(100, scope="unknown"), result(97, primary=False), result(direction="unknown"),
            result(100, audit="contradicted"), result(100, lower_is_better=True), result(agent=None),
            result(model=None), result(protocol=None), result(url=None), result(quote=None), result(measure=None),
            result(100, denominator=2), result(unit="fraction"), result(scale=True), result(-1),
            result(101), result(float("nan")), result(True),
            dict(metric="accuracy", score=100, scale=100, primary=True, scope="overall", direction="higher_is_better"),
        ]
        best, evidence = scoring.select(rows, 231)
        self.assertIsNone(best)
        self.assertEqual([x["score"] for x in evidence], [x["score"] for x in rows])
        self.assertTrue(all(x["excluded"] and x["pct"] is None for x in evidence))

    def test_native_metrics_keep_their_units_and_independent_protocols(self):
        loss = result(0.45, metric="Loss", unit="native", measure="loss", scale=None,
                      direction="lower_is_better", population="main")
        rows = [loss, dict(loss, score=0.32), dict(loss, score=0.50, protocol="tools"),
                dict(loss, score=0.1, setting="nonstandard"), dict(loss, score=0.2, population=None),
                dict(loss, score=0.03, scope="subset"), dict(loss, score=0.15, primary=False)]
        best, evidence = scoring.select(rows, None, populations={"main": {"name": "Test"}})
        self.assertIsNone(best)
        native = scoring.reported(evidence)
        self.assertEqual([r["score"] for r in native], [0.32, 0.50])
        self.assertTrue(all("pct" not in r and r["population_name"] == "Test" for r in native))

    def test_denominator(self):
        row = result(187, scale=232, unit="count", denominator=232)
        self.assertAlmostEqual(scoring.assess(row, 232)[0], 187 / 232 * 100)
        for change in [dict(denominator=None), dict(denominator=233), dict(scale=233), dict(score=99.5)]:
            self.assertIsNone(scoring.assess({**row, **change}, 232)[0])
        self.assertIsNone(scoring.assess(row, 231)[0])
        self.assertAlmostEqual(scoring.assess(row, None)[0], 187 / 232 * 100)
        best, evidence = scoring.select([row], 231)
        self.assertIsNone(best)
        self.assertAlmostEqual(scoring.follow_up(evidence, best)["pct"], 187 / 232 * 100)
        best, evidence = scoring.select([dict(row, scope="subset")], None)
        self.assertIsNone(scoring.follow_up(evidence, best))

    def test_one_standard_setting_is_sufficient(self):
        one = result(0.82, unit="fraction", scale=1, denominator=28)
        self.assertEqual(scoring.select([one], 28)[0]["pct"], 82)
        rows = [result(61), one, result(100, scope="subset"),
                result(99, setting="nonstandard"), result(98, via="Other benchmark"),
                result(94, setting="standard_model", agent=None, date="2027-01-01")]
        best, evidence = scoring.select(rows, 28, today=dt.date(2026, 12, 18))
        self.assertEqual(best["pct"], 82)
        self.assertIsNone(evidence[-1]["pct"])
        self.assertEqual(evidence[-1]["excluded"], "future date")
        self.assertEqual(evidence[4]["excluded"], "variant")
        self.assertEqual(len(evidence), 6)

    def test_numeric_reference_is_independent_of_supporting_citation_order(self):
        docs = records.passages({"s1": dict(kind="paper", url="original", text=PAPER)})
        values = {}
        lines = records.mark_numbers(docs["s1"]["passages"], values)
        self.assertIn("n6=32.5%", lines["s1.6"])
        for refs in [["s1.6", "s1.3"], ["s1.3", "s1.6"], []]:
            reading = result(99, value_id="n6", refs=refs, source="page", url="invented")
            saved = scores.publication(reading, docs, values)
            self.assertEqual((saved["url"], saved["source"]), ("original", "paper"))
            self.assertIn("passes 32.5%", saved["quote"])
            self.assertEqual(scoring.assess(saved, 120)[0], 32.5)
        with self.assertRaisesRegex(ValueError, "unknown passage"):
            scores.publication(dict(reading, refs=["s2.3"]), docs, values)

    def test_cell_and_uncertainty_have_distinct_ids(self):
        original = "Model 9.1% (91.8% ± 2.9% )"
        docs = records.passages({"s1": dict(kind="paper", url="original", text=original)})
        values = {}
        records.mark_numbers(docs["s1"]["passages"], values)
        with self.assertRaisesRegex(ValueError, "unknown value_id"):
            scores.publication(result(value_id="n10"), docs, values)
        saved = scores.publication(result(value_id="n2"), docs, values)
        self.assertEqual((saved["score"], saved["raw_value"], saved["quote"]), (91.8, "91.8%", original))

    def test_count_can_cite_a_separate_total(self):
        docs = records.passages({"s1": dict(kind="paper", url="original", text="Full set of 120 tasks.\nA passed 39.")})
        values = {}
        records.mark_numbers(docs["s1"]["passages"], values)
        reading = result(value_id="n2", unit="count", total_id="n1", refs=["s1.1"])
        saved = scores.publication(reading, docs, values)
        self.assertEqual(scoring.assess(saved, 120)[0], 32.5)
        with self.assertRaisesRegex(ValueError, "unknown total_id"):
            scores.publication(dict(reading, total_id="n3"), docs, values)

    def test_all_items_solved_cites_the_outcome_and_the_set_size(self):
        text = "Test set of 12 puzzles.\nA solved every puzzle."
        docs = records.passages({"s1": dict(kind="paper", url="original", text=text)})
        _, values = records.numbered(docs)
        reading = result(value_id="n1", total_id="n1", unit="count", refs=["s1.2"])
        saved = scores.publication(reading, docs, values)
        self.assertEqual(scoring.assess(saved, 12)[0], 100)
        self.assertEqual(scoring.assess(saved, 20)[1], "conflicting denominator")
        self.assertEqual(saved["refs"], ["s1.2", "s1.1"])

    def test_repair_only_sees_the_failed_result_and_its_sources(self):
        from bp.judge.reader import Reader
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        text = "Agent A solved 19%.\nAgent B solved 25%." + "\nMore context." * 10
        records.save_sources(state, dict(input="doc", text=text, sections=[("paper", "doc", 0, len(text))]))
        good, bad = result(value_id="n1"), result(value_id="bad", refs=["s1.2"])
        batch = (dict(id="id"), {"key": {"documents": "doc"}})
        for fix in ([], [dict(bad, value_id="n2")], [dict(bad, value_id="n1")]):
            calls = [json.dumps([good, bad]), json.dumps(fix)]
            with patch.object(scores.api, "complete", side_effect=calls) as send:
                answer = scores.review(batch, Reader("scores", scores.SYSTEM, state=state))["key"]
            self.assertEqual(send.call_count, 2)
            source = json.loads(send.call_args_list[0].args[1])["sources"]["s1"]["passages"]
            self.assertEqual(list(source), [f"s1.{i}" for i in range(1, 13)])
            self.assertEqual(list(json.loads(send.call_args.args[1])["sources"]), ["s1.2"])
            resolved = fix and fix[0]["value_id"] == "n2"
            self.assertEqual([r["score"] for r in answer["results"]], [19, 25] if resolved else [19])
            self.assertEqual(bool(answer.get("unresolved")), not resolved)

        reader = Reader("scores", scores.SYSTEM, state=state, backfill=True)
        with patch.object(scores.api, "complete", side_effect=[json.dumps([good, bad]), scores.api.CallError("timeout")]):
            self.assertEqual(scores.review(batch, reader), {})
            self.assertEqual(reader.deferred, [batch])

    def test_scope_follows_the_requested_target_even_with_release_notes_in_the_label(self):
        label = "Release 1.0 (package 1.0.4, revision 3)"
        for scope, pct in (("overall", 61), ("subset", None), ("variant", None), ("unknown", None)):
            outcome = result(61, version=label, scope=scope)
            bench = dict(id="demo", name="Demo 1.0", parent="root")
            ment = dict(cards=[], boards=[], scores=[outcome])
            row = priority.decide(bench, {"edition": {"name": "Demo 1.0"}}, None, ment, None,
                                  ({}, set()), dt.date(2026, 12, 1))
            self.assertEqual(row["score_pct"], pct)

    def test_full_result_survives_a_higher_score_on_a_named_selection(self):
        bench = dict(id="d", name="Demo")
        profile = dict(tasks_count=120, release={"subsets": [{"name": "Demo Short", "size": 80}]},
                       best_reported=result(41, denominator=120))
        ment = dict(cards=[], boards=[], scores=[result(98, version="Short", scope="subset"),
                                                      result(99, version="Demo Short", scope="subset")])
        out = priority.decide(bench, profile, None, ment, None, ({}, set()), dt.date(2026, 12, 1))
        self.assertEqual(out["score_pct"], 41)
        self.assertEqual([s["excluded"] for s in out["score_evidence"]], [None, "subset", "subset"])
