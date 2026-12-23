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

    def test_best_is_highest_of_all_sources(self):
        m = ment(scores=[result(40, source="leaderboard", date="2026-11-30"),
                         result(62.3, source="model card", date="2026-09-15")])
        row = decide(p=profile(best=result(11)), m=m)
        self.assertEqual(row["best"]["source"], "model card")
        self.assertEqual(row["saturation"], "Almost (50-80)")
        self.assertEqual(row["best"]["date"], "2026-09-15")

    def test_only_non_percent_scores_are_hard_to_define(self):
        row = decide(m=ment(boards=["LLM Stats"], scores=[{"score": 1512, "scale": None, "source": "leaderboard"}]))
        self.assertEqual(row["saturation"], "Hard to Define")

    def test_unknown_never_lowers(self):
        row = decide(m=ment(cards=2))
        self.assertEqual(row["saturation"], "Unknown")
        self.assertEqual(row["level"], "medium")


def documented():
    return dict(profile(), release={"tasks":"public","origin":["expert_written"],"verifier":["tests"]},
                quotes={"tasks":"public","origin":"experts","verifier":"unit tests"})


def adoption():
    data = ment(cards=2)
    for n, card in enumerate(data["cards"]):
        card.update(vendor=f"Lab{n}", url=f"https://example.org/{n}")
    return data


class Levels(unittest.TestCase):
    def test_shared_tasks_need_direct_use_and_distinct_vendor(self):
        m = adoption()
        m["cards"][1]["use"] = "shared_tasks"
        p = documented()
        p["release"]["tasks"] = "partial"
        self.assertEqual(decide(p=p, m=m)["level"], "critical")
        self.assertEqual(decide(p=p, m=m)["direct_vendors"], ["lab0"])
        m["cards"][0]["vendor"] = "Lab1"
        self.assertEqual(decide(p=p, m=m)["level"], "high")
        m["cards"][0].update(vendor="Lab0", use="shared_tasks")
        self.assertEqual(decide(p=p, m=m)["level"], "high")

    def test_sample_access_does_not_create_adapter_work(self):
        m = dict(adoption(), scope={"access": "samples"})
        row = decide(p=documented(), m=m)
        self.assertEqual(row["level"], "high")
        self.assertFalse(row["adapter_eligible"])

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
        self.assertEqual(row["level"], "high")
        self.assertEqual(row["direct_vendors"], [])
        self.assertIsNone(row["score_pct"])
        self.assertEqual([x["instrument"] for x in mentions["bp-2"]["scores"]], ["alt"])
        self.assertEqual(row["task_scope"]["reports"][0]["protocol_name"], "Alt")

    def test_direct_evidence(self):
        for change in ({"via":"Lite"},{"published":"2024-12-01"},{"vendor":"Lab0"},{"url":None}):
            m = adoption()
            m["cards"][1].update(change)
            self.assertEqual(decide(p=documented(), m=m)["level"], "high")
        self.assertEqual(decide(m=adoption())["level"], "medium")

    def test_emerging_requires_supported_comparison(self):
        review = dict(value="strong",tasks="supported",verifier="supported")
        prof = dict(documented(), _review=review)
        self.assertEqual(decide(p=prof)["level"],"high")
        review.update(peer={"id":"b"},difference="Adds real-time interaction")
        self.assertEqual(decide(p=prof)["level"],"critical")
        review["tasks"]="contradicted"
        self.assertEqual(decide(p=prof,m=adoption())["level"],"medium")

    def test_score_never_changes_level(self):
        for score in (None, 0, 20, 80, 99):
            m = adoption()
            m["scores"] = [result(score, source="model card")]
            x = decide(p=documented(),m=m)
            self.assertEqual(x["level"],"critical")
            self.assertFalse(any("solved" in text for text in x["reasons"]))

    def test_best_verified_score_wins_regardless_of_board(self):
        m = ment(boards=["Epoch AI"], scores=[result(90, source="leaderboard", board="LLM Stats"),
                                              result(69.9, source="leaderboard", board="Epoch AI")])
        self.assertEqual(decide(m=m)["best"]["score"], 90)

    def test_unverified_release_is_neutral(self):
        self.assertEqual(decide(m=ment(boards=["LLM Stats"]), p=profile(tasks="not_released"))["level"], "medium")

    def test_strong_attention_is_high(self):
        row = decide(p=documented(), sig={"github": {"stars": 2300}})
        self.assertEqual(row["level"], "high")
        self.assertIn("2,300 GitHub stars", row["reasons"])

    def test_fast_growth_is_high(self):
        sig = {"github": {"stars": 600}, "history": [{"date": "2026-11-03", "stars": 200}, {"date": "2026-12-01", "stars": 600}]}
        row = decide(p=documented(), sig=sig)
        self.assertEqual(row["level"], "high")
        self.assertIn("600 GitHub stars, +400 in the last month", row["reasons"])

    def test_authors_harbor_is_a_reason_not_a_level(self):
        # availability is not importance: the reason is stated, the level does not move
        row = decide(p=profile(tasks="not_stated", harbor="authors"))
        self.assertEqual(row["level"], "medium")
        self.assertIn("Authors already release it in Harbor format", row["reasons"])
        self.assertEqual(decide(p=profile(tasks="not_stated"), status="authors_harbor")["level"], "medium")

    def test_recent_score_alone_is_neutral(self):
        row = decide(b=bench(published="2026-11-28"), p=profile(best={"score": 35, "scale": 100, "metric": "accuracy"}))
        self.assertEqual(row["level"], "medium")
        self.assertTrue(row["new"])
        self.assertIn("Published 7 days ago", row["reasons"])
        missing = decide(b=bench(published="2026-11-28"))
        self.assertEqual(missing["level"], "medium")
        self.assertIsNone(missing["score_pct"])

    def test_new_but_partial_is_medium(self):
        self.assertEqual(decide(b=bench(published="2026-11-28"), p=profile(tasks="partial"))["level"], "medium")

    def test_new_without_room_is_medium(self):
        p = profile(best={"score": 70, "scale": 100, "metric": "accuracy"})
        self.assertEqual(decide(b=bench(published="2026-11-28"), p=p)["level"], "medium")

    def test_medium_and_low(self):
        self.assertEqual(decide()["level"], "medium")
        self.assertEqual(decide(p=profile(tasks="partial"))["level"], "medium")
        self.assertEqual(decide(p=profile(tasks="not_stated"))["level"], "medium")      # not stated is unknown, not a no
        self.assertEqual(decide(p=dict(profile(tasks="not_released"), quotes={"tasks":"unreleased"}))["level"], "low")

    def test_new_from_first_seen_when_published_unknown(self):
        row = decide(b=bench(published=None, first_seen="2026-12-01"))
        self.assertTrue(row["new"])
        self.assertIn("First seen 4 days ago", row["reasons"])
        self.assertFalse(decide(b=bench(published="2026-10-01", first_seen="2026-12-01"))["new"])

    def test_done_keeps_level(self):
        row = decide(p=documented(),m=adoption(), status="registry")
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
        self.assertEqual(rows["bp-000006"]["level"], "high")
        self.assertEqual(rows["bp-000001"]["level"], "high")
        self.assertEqual(rows["bp-000016"]["level"], "critical")
        self.assertTrue(rows["bp-000001"]["done"])
        self.assertEqual(rows["bp-000013"]["level"], "medium")
        self.assertEqual(rows["bp-000017"]["level"], "medium")       # SWE-sweep lacks a score
        self.assertEqual(rows["bp-000018"]["saturation"], "Hard to Define")
        self.assertEqual(rows["bp-000020"]["level"], "medium")       # tasks not stated: an unknown is not a no


if __name__ == "__main__":
    unittest.main()
