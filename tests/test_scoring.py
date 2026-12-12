import unittest
from bp import scoring
from bp.judge import schema
from tests.test_judge import good_profile, PAPER


def result(metric, score, scale=100, **kw):
    return dict(metric=metric, score=score, scale=scale, source="paper", **kw)


class Evidence(unittest.TestCase):
    def test_native_units_and_partial_results(self):
        for row in [
            result("mean final-state error rate", 0.989, 1),
            result("Brier score", 0.122, 1),
            result("Elo", 1163),
            result("harmful-action rate", 0),
            result("Lite joint pass rate", 48),
            result("accuracy", 100, protocol="cohort subset 2/2"),
            result("accuracy", 100, scope="subset"),
            result("accuracy", 77, primary=False),
            result("success rate", 98, direction="lower_is_better"),
            result("accuracy", 97, quote="97% on Easy"),
            result(None, 100),
            result("accuracy", 10, None),
            result("accuracy", -1),
        ]:
            with self.subTest(row=row):
                winner, evidence = scoring.select([row], None, ())
                self.assertIsNone(winner)
                self.assertTrue(evidence[0]["excluded"])

    def test_denominator(self):
        row = result("tasks completed", 27, 36)
        self.assertEqual(scoring.assess(row, 36)[0], 75)
        self.assertIsNone(scoring.assess(row, 50)[0])
        self.assertIsNone(scoring.assess(result("tasks passed out of 60", 27, 36), 36)[0])

    def test_protocol_and_provenance(self):
        primary = result("accuracy", 0.48, 1, protocol="standard")
        other = dict(primary, source="external", score=1, protocol="extra attempts", date="*id011")
        best, evidence = scoring.select([primary, other], None, ())
        self.assertEqual(best["pct"], 48)
        self.assertEqual(evidence[1]["raw_date"], "*id011")
        self.assertIsNone(evidence[1]["date"])
        self.assertIsNone(scoring.select([dict(primary, source="external"), other], None, ())[0])

    def test_multiple_results_validate_independently(self):
        row = good_profile()
        row["other_results"] = [dict(row["best_reported"], scale=None), dict(row["best_reported"], score=94)]
        clean, problems = schema.validate_profile(row, PAPER)
        self.assertTrue(problems)
        self.assertEqual(len(clean["other_results"]), 1)
        self.assertIsNone(clean["other_results"][0]["scale"])
        self.assertFalse(clean["other_results"][0]["primary"])
