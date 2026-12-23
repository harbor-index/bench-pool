import datetime as dt
import unittest

from bp import scoring
from bp.judge import schema, store
from tests.test_judge import PAPER, good_profile


def result(score=89, **changes):
    row = dict(metric="Joint pass", measure="task_success", score=score, scale=100, unit="percent",
               scope="overall", primary=True, direction="higher_is_better", setting="standard_agent",
               agent="Agent A", model="Model A", protocol="default tools", source="paper",
               quote=f"Agent A solved {score}% of the evaluation.", url="https://example.org/paper")
    return {**row, **changes}


class Evidence(unittest.TestCase):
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

    def test_denominator(self):
        row = result(187, scale=232, unit="count", denominator=232)
        self.assertAlmostEqual(scoring.assess(row, 232)[0], 187 / 232 * 100)
        for change in [dict(denominator=None), dict(denominator=233), dict(scale=233), dict(score=99.5)]:
            self.assertIsNone(scoring.assess({**row, **change}, 232)[0])
        self.assertIsNone(scoring.assess(row, 231)[0])
        self.assertIsNone(scoring.assess(row, None)[0])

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

    def test_multiple_results_validate_independently_and_bind_to_source(self):
        row = good_profile()
        best = row.pop("best_reported")
        row["other_results"] = [best, dict(best, source="readme"), dict(best, score=31), dict(best, score=94)]
        clean, problems = schema.validate_profile(row, PAPER)
        self.assertTrue(problems)
        packet = {"id": row["id"], "read": {}, "input": "digest", "text": PAPER,
                  "sections": [("paper", "https://example.org/paper", 0, len(PAPER))]}
        stamped = store.stamp("profile", clean, "local", "judge", "profile-4", packet)
        winner, evidence = scoring.select(stamped["other_results"], 120)
        self.assertEqual(len(evidence), 2)
        self.assertEqual(winner["pct"], 32.5)
        self.assertEqual(winner["url"], "https://example.org/paper")
        self.assertEqual(evidence[1]["excluded"], "source unconfirmed")

    def test_quoted_digits_and_denominator_must_match(self):
        row = good_profile()
        row["best_reported"].update(score=91, quote="Example Model 4, passes 91% of tasks")
        clean, _ = schema.validate_profile(row, PAPER.replace("32.5%", "9.1%"))
        self.assertIsNone(clean["best_reported"])
        row["best_reported"].update(score=91, unit="count", scale=120, quote="Example Model 4, passes 91")
        clean, _ = schema.validate_profile(row, PAPER.replace("32.5%", "91.8%"))
        self.assertIsNone(clean["best_reported"])
        clean, _ = schema.validate_profile(row, PAPER.replace("32.5%", "91 out of 100"))
        self.assertIsNone(clean["best_reported"]["denominator"])

    def test_incomplete_judgment_preserves_raw_score(self):
        row = good_profile()
        row["best_reported"].update(denominator=10, measure="unknown-value", url="https://fake.invalid")
        clean, problems = schema.validate_profile(row, PAPER)
        self.assertTrue(problems)
        r = clean["best_reported"]
        self.assertEqual(r["score"], 32.5)
        self.assertNotIn("url", r)
        self.assertEqual((r["measure"], r["scope"]), ("unknown", "unknown"))
