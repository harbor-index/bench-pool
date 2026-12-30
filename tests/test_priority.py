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
from tests.test_scoring import result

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


def decide(b=None, p=None, sig=None, m=None, status=None, gaps=NO_GAP, review=None):
    return P.decide(b or bench(), p or profile(), sig, m, status, gaps, TODAY, review=review)


class Outcomes(unittest.TestCase):
    def test_best_is_highest_of_all_sources(self):
        m = ment(scores=[result(40, source="leaderboard", date="2026-11-30"),
                         result(62.3, source="model card", date="2026-09-15")])
        row = decide(p=profile(best=result(11)), m=m)
        self.assertEqual(row["best"]["source"], "model card")
        self.assertEqual(row["score_pct"], 62.3)
        self.assertEqual(row["best"]["date"], "2026-09-15")

    def test_native_score_has_no_completion_rate(self):
        row = decide(m=ment(boards=["LLM Stats"], scores=[{"score": 1512, "scale": None, "source": "leaderboard"}]))
        self.assertIsNone(row["score_pct"])

    def test_unknown_never_lowers(self):
        row = decide(m=ment(cards=2))
        self.assertIsNone(row["score_pct"])
        self.assertIsNone(row["level"])


def documented():
    return dict(profile(), release={"tasks":"public","origin":["expert_written"],"verifier":["tests"]},
                quotes={"tasks":"public","origin":"experts","verifier":"unit tests"})


def adoption():
    data = ment(cards=2)
    for n, card in enumerate(data["cards"]):
        card.update(vendor=f"Lab{n}", url=f"https://example.org/{n}")
    return data


class Levels(unittest.TestCase):
    study = dict(stars=4, note="The controlled comparison isolates the cause of failure.")

    def test_adoption_is_context_only(self):
        m = adoption()
        m["cards"][1]["use"] = "shared_tasks"
        row = decide(p=documented(), m=m)
        self.assertIsNone(row["level"])
        self.assertEqual(row["direct_vendors"], ["lab0"])
        m["cards"][0].update(use="shared_tasks")
        self.assertEqual(decide(p=documented(), m=m)["direct_vendors"], [])
        self.assertEqual(decide(m=m, review=self.study)["level"], "critical")

    def test_access_is_separate_from_priority(self):
        row = decide(p=documented(), m=dict(adoption(), scope={"access": "samples"}), review=self.study)
        self.assertEqual(row["level"], "critical")
        self.assertFalse(row["adapter_eligible"])
        self.assertTrue(decide(p=documented(), review=self.study)["adapter_eligible"])
        self.assertTrue(decide(p=documented(), review=dict(self.study, stars=1))["adapter_eligible"])

    def test_protocol_mapping_preserves_unknowns(self):
        b, alt = bench(), bench(id="bp-2", name="Alternate")
        st = {"benchmarks": [b, alt], "by_id": {b["id"]: b, alt["id"]: alt},
              "task_scopes": {"bp-1": {
                  "name": "Demo", "protocols": {"Alt": {"kind": "variant", "target": "bp-2",
                                                      "instruments": ["alt"]}},
                  "reports": {"https://example.org/1": "Alt"}}},
              "model_cards": {"benchmarks": [{"name": "Demo", "cards": adoption()["cards"],
                  "metric": "accuracy", "scores": [{"instrument": x, "score": 82, "scale": 100}
                                                    for x in ("alt", "unknown")]}]},
              "leaderboards": {}}
        mentions = P.mentions(st, TODAY)
        row = decide(p=documented(), m=mentions["bp-1"])
        self.assertIsNone(row["level"])
        self.assertEqual(row["direct_vendors"], [])
        self.assertIsNone(row["score_pct"])
        self.assertEqual([x["instrument"] for x in mentions["bp-2"]["scores"]], ["alt"])
        self.assertEqual(row["task_scope"]["reports"][0]["protocol_name"], "Alt")

    def test_direct_evidence(self):
        for change in ({"via":"Lite"},{"published":"2024-12-01"},{"vendor":"Lab0"},{"url":None}):
            m = adoption()
            m["cards"][1].update(change)
            self.assertEqual(decide(p=documented(), m=m)["direct_vendors"], ["lab0"])
        self.assertIsNone(decide(m=adoption())["level"])

    def test_research_priority_ignores_popularity_saturation_and_recency(self):
        for score in (None, 0, 20, 80, 99):
            m = adoption()
            m["scores"] = [result(score, source="model card")]
            row = decide(b=bench(published="2026-11-28"), p=documented(), m=m,
                         sig={"github": {"stars": 2300}}, review=self.study)
            self.assertEqual(row["level"], "critical")
            self.assertEqual(row["reasons"][0], self.study["note"])
            self.assertIn("2,300 GitHub stars", row["reasons"])
            self.assertIn("Published 7 days ago", row["reasons"])
            self.assertEqual(decide(p=documented(), review=self.study)["level"], row["level"])

    def test_best_verified_score_wins_regardless_of_board(self):
        m = ment(boards=["Epoch AI"], scores=[result(90, source="leaderboard", board="LLM Stats"),
                                              result(69.9, source="leaderboard", board="Epoch AI")])
        self.assertEqual(decide(m=m)["best"]["score"], 90)

    def test_room_and_reuse_do_not_substitute_for_research_evidence(self):
        sig = {"github": {"stars": 600}, "history": [{"date": "2026-11-03", "stars": 200},
                                                     {"date": "2026-12-01", "stars": 600}]}
        row = decide(p=profile(tasks="not_stated", harbor="authors"), sig=sig)
        self.assertIn("600 GitHub stars, +400 in the last month", row["reasons"])
        self.assertIn("Authors already release it in Harbor format", row["reasons"])
        self.assertIsNone(row["level"])
        self.assertIsNone(decide(p=profile(tasks="not_released"))["level"])

    def test_new_from_first_seen_when_published_unknown(self):
        row = decide(b=bench(published=None, first_seen="2026-12-01"))
        self.assertTrue(row["new"])
        self.assertIn("First seen 4 days ago", row["reasons"])
        self.assertFalse(decide(b=bench(published="2026-10-01", first_seen="2026-12-01"))["new"])

    def test_done_keeps_level(self):
        row = decide(p=documented(), m=adoption(), status="registry", review=self.study)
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
        row = decide(sig={"citations": {"count": 62}}, p=profile(best=result(11)))
        self.assertIn("62 citations", row["reasons"])
        self.assertEqual(row["score_pct"], 11)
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
        self.assertEqual(gap, {9, 10, 11})

    def test_children_and_listed_do_not_count(self):
        st = {"benchmarks": [{"id": "a", "area": 1, "parent": None}, {"id": "b", "area": 1, "parent": "a"},
                             {"id": "c", "area": 1, "parent": None}],
              "harbor_status": {"a": {"status": "registry"}, "b": {"status": "adapter_merged"}, "c": {"status": "listed"}}}
        self.assertEqual(P.area_gaps(st)[0][1], 1)


class Matching(unittest.TestCase):
    def test_equal_external_rows_share_a_review_but_distinct_settings_stay(self):
        b = bench()
        a = dict(model="M", score=75, protocol="single")
        entry = dict(name=b["name"], cards=[], scores=[a, dict(a), dict(a, protocol="multiple")])
        st = dict(benchmarks=[b], by_id={b["id"]: b}, model_cards={"benchmarks": [entry]}, leaderboards={})
        scores = P.mentions(st, TODAY)[b["id"]]["scores"]
        self.assertEqual([s["protocol"] for s in scores], ["single", "multiple"])

    def test_ambiguous_name_does_not_fall_through_to_another_edition(self):
        benches = [dict(id="a", name="Demo"), dict(id="b", name="Demo"), dict(id="c", name="Demo Pro")]
        entry = dict(name="Demo", aliases=["Demo Pro"], cards=[dict(model="M", published="2026-10-01")],
                     scores=[dict(model="M", score=92)])
        state = dict(benchmarks=benches, by_id={b["id"]: b for b in benches},
                     model_cards=dict(benchmarks=[entry]), leaderboards={})
        self.assertEqual(P.mentions(state, TODAY), {})
        benches.pop(1)
        self.assertEqual(list(P.mentions(state, TODAY)), ["a"])
        entry["scores"][0]["instrument"] = "demo_pro"
        self.assertEqual(P.mentions(state, TODAY)["a"]["scores"][0]["via"], "Demo Pro")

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
        self.assertTrue(all(r["level"] is None for r in rows.values()))
        self.assertTrue(rows["bp-000001"]["done"])
        self.assertIsNone(rows["bp-000018"]["score_pct"])


if __name__ == "__main__":
    unittest.main()
