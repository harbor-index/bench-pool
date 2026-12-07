"""Each priority rule, on small hand-made inputs, plus the fixture state end to end.

    python3 -m unittest discover -s tests -p "test_priority.py"
"""
import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bp import priority as P  # noqa: E402

TODAY = dt.date(2026, 12, 5)
NO_GAP = ({a: 5 for a in range(1, 11)}, set())


def bench(**kw):
    b = {"id": "bp-1", "name": "Demo", "area": 1, "parent": None, "published": "2025-01-01", "first_seen": "2026-08-01"}
    b.update(kw)
    return b


def profile(tasks="public", harbor="no", best=None):
    return {"include": "yes", "release": {"tasks": tasks}, "harbor_format": {"value": harbor}, "best_reported": best}


def ment(cards=0, boards=(), scores=()):
    return {"cards": [{"model": f"M{i}", "published": f"2026-0{i + 1}-01"} for i in range(cards)],
            "boards": [{"source": s} for s in boards], "scores": list(scores)}


def decide(b=None, p=None, sig=None, m=None, status=None, gaps=NO_GAP):
    return P.decide(b or bench(), p or profile(), sig, m, status, gaps, TODAY)


class Saturation(unittest.TestCase):
    def test_buckets(self):
        self.assertEqual(P.bucket(5, True), "No (<20)")
        self.assertEqual(P.bucket(20, True), "Somewhat (20-50)")
        self.assertEqual(P.bucket(50, True), "Almost (50-80)")
        self.assertEqual(P.bucket(80, True), "Almost (50-80)")
        self.assertEqual(P.bucket(80.1, True), "Yes (>80)")
        self.assertEqual(P.bucket(None, False), "Unknown")
        self.assertEqual(P.bucket(None, True), "Hard to Define")

    def test_scales(self):
        self.assertEqual(P.percent(0.31, 1), 31.0)
        self.assertEqual(P.percent(45, 100), 45.0)
        self.assertIsNone(P.percent(1512, None))      # an Elo is not a percentage
        self.assertIsNone(P.percent(140, 100))        # out of range

    def test_best_is_highest_of_all_sources(self):
        m = ment(scores=[{"score": 40, "scale": 100, "source": "leaderboard", "date": "2026-11-30"},
                         {"score": 62.3, "scale": 100, "source": "model card", "date": "2026-09-15"}])
        row = decide(p=profile(best={"score": 11, "scale": 100}), m=m)
        self.assertEqual(row["best"]["source"], "model card")
        self.assertEqual(row["saturation"], "Almost (50-80)")
        self.assertEqual(row["best"]["date"], "2026-09-15")

    def test_only_non_percent_scores_are_hard_to_define(self):
        row = decide(m=ment(boards=["LLM Stats"], scores=[{"score": 1512, "scale": None, "source": "leaderboard"}]))
        self.assertEqual(row["saturation"], "Hard to Define")

    def test_unknown_never_lowers(self):
        row = decide(m=ment(cards=2))
        self.assertEqual(row["saturation"], "Unknown")
        self.assertEqual(row["level"], "critical")


class Levels(unittest.TestCase):
    def test_critical_needs_named_public_not_saturated(self):
        self.assertEqual(decide(m=ment(cards=1))["level"], "critical")
        self.assertEqual(decide(m=ment(boards=["Epoch AI"]), p=profile(tasks="partial"))["level"], "critical")

    def test_saturated_is_medium_at_most(self):
        m = ment(cards=3, scores=[{"score": 85.2, "scale": 100, "source": "model card"}])
        row = decide(m=m)
        self.assertEqual(row["level"], "medium")                     # still reported by frontier labs
        self.assertTrue(any("close to solved" in r for r in row["reasons"]))
        quiet = decide(m=ment(scores=[{"score": 95.5, "scale": 100, "source": "leaderboard", "board": "LLM Stats"}]),
                       sig={"github": {"stars": 9000}})
        self.assertEqual(quiet["level"], "low")                      # solved and no longer reported: stars do not rescue it

    def test_listing_score_yields_to_a_maintained_board(self):
        m = ment(boards=["Epoch AI"], scores=[{"score": 90, "scale": 100, "source": "leaderboard", "board": "LLM Stats"},
                                              {"score": 69.9, "scale": 100, "source": "leaderboard", "board": "Epoch AI"}])
        self.assertEqual(decide(m=m)["best"]["score"], 69.9)

    def test_named_but_tasks_not_released_is_high(self):
        self.assertEqual(decide(m=ment(boards=["LLM Stats"]), p=profile(tasks="not_released"))["level"], "high")

    def test_strong_attention_is_high(self):
        row = decide(sig={"github": {"stars": 2300}})
        self.assertEqual(row["level"], "high")
        self.assertIn("2,300 GitHub stars", row["reasons"])

    def test_fast_growth_is_high(self):
        sig = {"github": {"stars": 600}, "history": [{"date": "2026-11-03", "stars": 200}, {"date": "2026-12-01", "stars": 600}]}
        row = decide(sig=sig)
        self.assertEqual(row["level"], "high")
        self.assertIn("600 GitHub stars, +400 in the last month", row["reasons"])

    def test_authors_harbor_is_a_reason_not_a_level(self):
        # availability is not importance: the reason is stated, the level does not move
        row = decide(p=profile(tasks="not_stated", harbor="authors"))
        self.assertEqual(row["level"], "medium")
        self.assertIn("Authors already release it in Harbor format", row["reasons"])
        self.assertEqual(decide(p=profile(tasks="not_stated"), status="authors_harbor")["level"], "medium")

    def test_new_with_room_and_public_is_high(self):
        row = decide(b=bench(published="2026-11-28"))
        self.assertEqual(row["level"], "high")
        self.assertTrue(row["new"])
        self.assertIn("Published 7 days ago", row["reasons"])
        self.assertIn("No score reported yet", row["reasons"])

    def test_new_but_partial_is_medium(self):
        self.assertEqual(decide(b=bench(published="2026-11-28"), p=profile(tasks="partial"))["level"], "medium")

    def test_new_without_room_is_medium(self):
        p = profile(best={"score": 70, "scale": 100})
        self.assertEqual(decide(b=bench(published="2026-11-28"), p=p)["level"], "medium")

    def test_medium_and_low(self):
        self.assertEqual(decide()["level"], "medium")
        self.assertEqual(decide(p=profile(tasks="partial"))["level"], "medium")
        self.assertEqual(decide(p=profile(tasks="not_stated"))["level"], "medium")      # not stated is unknown, not a no
        self.assertEqual(decide(p=profile(tasks="not_released"))["level"], "low")

    def test_new_from_first_seen_when_published_unknown(self):
        row = decide(b=bench(published=None, first_seen="2026-12-01"))
        self.assertTrue(row["new"])
        self.assertIn("First seen 4 days ago", row["reasons"])
        self.assertFalse(decide(b=bench(published="2026-10-01", first_seen="2026-12-01"))["new"])

    def test_done_keeps_level(self):
        row = decide(m=ment(cards=1), status="registry")
        self.assertEqual(row["level"], "critical")
        self.assertTrue(row["done"])
        self.assertNotIn("done", decide(m=ment(cards=1), status="adapter_review"))


class Reasons(unittest.TestCase):
    def test_model_card_sentence(self):
        cards = [{"model": "GPT-6", "published": "2026-10-01"}, {"model": "Claude Opus 5", "published": "2026-09-15"},
                 {"model": "GPT-6", "published": "2026-10-01"}]
        row = decide(m={"cards": cards, "boards": [], "scores": []})
        self.assertIn("Named on 2 frontier model cards in the last 12 months, most recently GPT-6 (2026-10)", row["reasons"])

    def test_leaderboard_sentence(self):
        row = decide(m=ment(boards=["LLM Stats", "Epoch AI", "LLM Stats"]))
        self.assertIn("Tracked by Epoch AI and LLM Stats", row["reasons"])

    def test_citations_and_room(self):
        row = decide(sig={"citations": {"count": 62}}, p=profile(best={"score": 11, "scale": 100}))
        self.assertIn("62 citations", row["reasons"])
        self.assertIn("Best known score 11% in the paper: far from solved", row["reasons"])
        self.assertIn("Tasks are public", row["reasons"])

    def test_small_numbers_are_not_reasons(self):
        row = decide(sig={"github": {"stars": 12}, "citations": {"count": 3}})
        self.assertFalse(any("stars" in r or "citations" in r for r in row["reasons"]))

    def test_gap(self):
        counts = {a: 4 for a in range(1, 11)}
        counts.update({7: 3, 8: 0, 9: 1})
        row = decide(b=bench(area=7), gaps=(counts, {7, 8, 9}))
        self.assertIn("Only 3 adapters merged or in progress in Professional Domains", row["reasons"])
        row = decide(b=bench(area=8), gaps=(counts, {7, 8, 9}))
        self.assertIn("No adapter merged or in progress yet in Safety & Security", row["reasons"])


class AreaGap(unittest.TestCase):
    def test_lowest_third_counts_all_areas(self):
        st = {"benchmarks": [], "harbor_status": {}}
        n = 0
        for area, adapted in {1: 6, 2: 5, 3: 4, 4: 4, 5: 3, 6: 3, 7: 2, 8: 1, 9: 0}.items():
            for _ in range(adapted):
                n += 1
                st["benchmarks"].append({"id": f"b{n}", "area": area, "parent": None})
                st["harbor_status"][f"b{n}"] = {"status": "adapter_working"}
        counts, gap = P.area_gaps(st)
        self.assertEqual(counts[10], 0)
        self.assertEqual(gap, {8, 9, 10})               # 0, 0, 1 are the lowest third of ten areas

    def test_children_and_listed_do_not_count(self):
        st = {"benchmarks": [{"id": "a", "area": 1, "parent": None}, {"id": "b", "area": 1, "parent": "a"},
                             {"id": "c", "area": 1, "parent": None}],
              "harbor_status": {"a": {"status": "registry"}, "b": {"status": "adapter_merged"}, "c": {"status": "listed"}}}
        self.assertEqual(P.area_gaps(st)[0][1], 1)


class Matching(unittest.TestCase):
    def test_alias_and_child_roll_up(self):
        st = {"benchmarks": [{"id": "p", "name": "MCP Atlas", "aliases": ["Model Context Protocol Atlas"], "parent": None},
                             {"id": "c", "name": "OSWorld-Verified", "parent": "o"},
                             {"id": "o", "name": "OSWorld", "parent": None}],
              "model_cards": {"benchmarks": [{"name": "Model Context Protocol Atlas", "cards": [{"model": "X", "published": "2026-10-01"}, {"model": "Old", "published": "2024-07-23"}, {"model": "Small", "vendor": "Ai2", "published": "2026-10-01"}], "scores": []},
                                             {"name": "OSWorld Verified", "cards": [{"model": "Y", "published": "2026-10-01"}],
                                              "scores": [{"score": 82, "scale": 100}]}]},
              "leaderboards": {"benchmarks": [{"name": "mcp-atlas", "source": "Epoch AI", "top": {"score": 50, "scale": 100}},
                                              {"name": "mcp-atlas", "source": "LLM Stats", "top": {"score": 55, "scale": 100}},
                                              {"name": "mcp-atlas", "source": "Benchmark Saturation", "top": {"score": 99, "scale": 100}}]}}
        st["by_id"] = {b["id"]: b for b in st["benchmarks"]}
        m = P.mentions(st, TODAY)
        self.assertEqual(len(m["p"]["cards"]), 1)                    # not the 2024 card, not the small lab's
        self.assertEqual([b["source"] for b in m["p"]["boards"]], ["Epoch AI"])       # LLM Stats lists, it does not track
        self.assertEqual(sorted(x["score"] for x in m["p"]["scores"]), [50, 55])      # the one-off study gives no score
        self.assertNotIn("c", m)
        self.assertEqual(m["o"]["cards"][0]["via"], "OSWorld-Verified")
        self.assertEqual(m["o"]["scores"][0]["via"], "OSWorld-Verified")


class Fixture(unittest.TestCase):
    def test_levels_on_fixture(self):
        st = P.load(ROOT / "tests" / "fixtures" / "state")
        rows = {r["id"]: r for r in P.compute(st, TODAY)}
        self.assertEqual(len(rows), 14)                              # include yes, top level only
        self.assertNotIn("bp-000021", rows)                          # include no
        self.assertNotIn("bp-000022", rows)                          # unreadable
        self.assertNotIn("bp-000002", rows)                          # a child
        self.assertEqual(rows["bp-000006"]["level"], "critical")     # FrontierSWE: leaderboards, public, 31%
        self.assertEqual(rows["bp-000001"]["level"], "critical")     # SWE-bench: a saturated subset does not count against the whole
        self.assertTrue(rows["bp-000001"]["done"])
        self.assertEqual(rows["bp-000013"]["level"], "high")         # ATLAS-Finance: new, room, public
        self.assertEqual(rows["bp-000017"]["level"], "high")         # SWE-sweep: new, room, public
        self.assertEqual(rows["bp-000018"]["saturation"], "Hard to Define")
        self.assertEqual(rows["bp-000020"]["level"], "medium")       # tasks not stated: an unknown is not a no


if __name__ == "__main__":
    unittest.main()
