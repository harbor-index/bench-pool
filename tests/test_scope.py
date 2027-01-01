import unittest
from unittest.mock import patch

from bp import scoring
from bp.judge import packets, schema, scores, verify
from tests.test_judge import PAPER, good_profile
from tests.test_scoring import result


class ScopeReading(unittest.TestCase):
    def profile(self, groups):
        answer = dict(good_profile(), populations=groups, collection_count_id="n1")
        return schema.validate_profile(answer, PAPER, sections=[("paper", "doc", 0, len(PAPER))])

    def test_one_choice_controls_the_count_and_both_readers(self):
        main = dict(id="main", name="Official comparison", count_id="n4", refs=["s1.4"])
        other = dict(id="public", name="Public evaluation", count_id="n3", refs=["s1.4"])
        profile, issues = self.profile([other, main])
        self.assertFalse(issues)
        self.assertEqual((profile["tasks_count"], profile["collection_count"]), (40, 120))
        bench = dict(id="a", name="Example")
        target = scores.comparison(bench, profile)
        self.assertEqual(target["populations"], verify.material(bench, profile)["scope"]["populations"])
        self.assertEqual(target["populations"]["public"]["count"], 80)
        self.assertIsNone(self.profile([other])[0]["tasks_count"])
        self.assertIsNone(self.profile([other, other])[0])
        profile, issues = self.profile([dict(main, count_id="n999")])
        self.assertIsNone(profile["tasks_count"])
        self.assertIn("unknown count_id", issues[0])

    def test_equal_sized_populations_do_not_share_winners(self):
        populations = {k: dict(name=k, count=50) for k in ["main", "final"]}
        rows = [result(94, population="final"), result(32, population="main"), result(99)]
        winner, evidence = scoring.select(rows, 50, populations=populations)
        self.assertEqual(winner["pct"], 32)
        self.assertEqual(scoring.comparisons(evidence)["final"]["pct"], 94)
        self.assertEqual(evidence[2]["excluded"], "incomplete evidence")
        self.assertIsNone(scoring.select(rows, None, populations={})[0])

    def test_dataset_card_keeps_split_metadata(self):
        raw = "---\ndataset_info:\n  splits:\n  - name: test\n    num_examples: 321\n---\n# Evaluation"
        with patch.object(packets.common, "fetch_text", return_value=raw):
            card = packets._hf_card("org/data")
        self.assertIn("name: test\n    num_examples: 321", card["text"])
        self.assertIn("# Evaluation", card["text"])

    def test_rating_does_not_receive_unconfirmed_numbers(self):
        bench = dict(id="demo", name="Example")
        source = {"source": "paper", "reason": "ambiguous", "pct": 97, "model": "Unverified"}
        target = verify.target_for(bench, {"profiles": {"demo": {}}, "score_questions": {"demo": source}})
        self.assertEqual(target["unconfirmed"], {"source": "paper", "reason": "ambiguous"})
