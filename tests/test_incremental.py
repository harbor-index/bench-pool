import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from bp import common, plan, priority, scoring
from bp.judge import packets, queue, schema, scores, store
from tests.test_external_scores import TODAY, fixture
from tests.test_judge import PAPER, good_profile
from tests.test_scoring import result


class Refresh(unittest.TestCase):
    def test_failed_rechecks_yield_the_daily_slots_without_losing_the_old_profiles(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            cache = packets.Cache(state / "cache", offline=True)
            benches = [dict(id=str(i), name=f"Demo {i}", repo=f"lab/demo{i}") for i in range(6)]
            rows = [dict(id=b["id"], input="old", include="yes", judged_by={"prompt": "profile-4"},
                         read={"readme": True}) for b in benches]
            common.write_jsonl(state / "benchmarks.jsonl", benches)
            common.write_jsonl(state / "profiles.jsonl", rows)
            common.write_jsonl(state / "priority.jsonl", [dict(id=b["id"], follow_up={"source": "readme"}) for b in benches])

            def selected(day, **kwargs):
                due = queue.profile_due(state, cache, "profile-4", today=TODAY + timedelta(days=day), **kwargs)
                return [b["id"] for b, _ in queue.select_profiles(due)]

            self.assertEqual(selected(0), ["0", "1", "2"])
            with patch.object(common, "now", return_value=TODAY.isoformat() + "T16:00:00Z"):
                store.merge("profile", state, [dict(id=str(i), include="unreadable") for i in range(3)])
            saved = common.read_jsonl(state / "profiles.jsonl")[0]
            self.assertEqual((saved["include"], saved["input"]), ("yes", "old"))
            self.assertEqual(selected(1), ["3", "4", "5"])
            self.assertEqual(selected(1, ids=["0"], force=True)[0], "0")
            self.assertEqual(selected(queue.RETRY_UNREADABLE_DAYS), ["0", "1", "2"])
            cache.put("https://github.com/lab/demo1", dict(ok=True, text=PAPER))
            self.assertIn("1", selected(1))

    def test_failed_edition_and_source_retries_use_the_last_attempt(self):
        row = dict(include="yes", judged_at="2025-01-01", judged_by={"prompt": "profile-4"},
                   last_attempt={"at": TODAY.isoformat()})
        later = TODAY + timedelta(days=queue.RETRY_UNREADABLE_DAYS)
        child = dict(id="v", name="Demo 1", parent="root", relation="version")
        self.assertFalse(queue.needs_edition(child, row, TODAY))
        self.assertTrue(queue.needs_edition(child, row, later))
        cache = packets.Cache(offline=True)
        self.assertIsNone(queue.profile_reason(child, row, "profile-4", cache, TODAY))
        self.assertEqual(queue.profile_reason(child, row, "profile-4", cache, later), "retry")

    def test_only_new_material_bypasses_the_retry_interval(self):
        bench = dict(id="b", name="Demo", repo="lab/demo")
        url = "https://github.com/lab/demo"
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            cache = packets.Cache(state / "cache", offline=True)
            old = dict(id="b", include="yes", input="old", source_urls=[], judged_by={"prompt": "profile-4"})
            common.write_jsonl(state / "profiles.jsonl", [old])
            cache.put(url, dict(ok=True, text=PAPER))
            failed = packets.unreadable_row(packets.build(bench, cache), "local", "profile-4")
            store.merge("profile", state, [dict(failed, source_urls=[url])])
            saved, = common.read_jsonl(state / "profiles.jsonl")
            self.assertIsNone(queue.profile_reason(bench, saved, "profile-4", cache))
            cache.put(url, dict(ok=True, text=PAPER + "New release."))
            self.assertEqual(queue.profile_reason(bench, saved, "profile-4", cache), "input")
            bench["arxiv"] = "2611.00001"
            self.assertEqual(queue.profile_reason(bench, saved, "profile-4", cache), "source")

    def test_replaced_urls_do_not_block_changed_material_but_missing_pages_do(self):
        bench = dict(id="a", name="Example", repo="Lab/Repo", links=[{"url": "https://doi.org/new"}])
        prev = dict(include="yes", judged_by={"prompt": "profile-4"}, input="old",
                    read={"readme": True, "pages": ["https://github.com/lab/Repo", "https://doi.org/old"]})
        with tempfile.TemporaryDirectory() as folder:
            cache = packets.Cache(Path(folder), offline=True)
            cache.put("https://doi.org/new", dict(ok=True, text=PAPER))
            self.assertIsNone(queue.profile_reason(bench, prev, "profile-4", cache))
            cache.put("https://github.com/Lab/Repo", dict(ok=True, text=PAPER))
            self.assertEqual(queue.profile_reason(bench, prev, "profile-4", cache), "input")
            bench["links"] = [{"url": "https://doi.org/old"}]
            self.assertIsNone(queue.profile_reason(bench, prev, "profile-4", cache))

    def test_old_child_gets_one_edition_review_even_if_evidence_is_inconclusive(self):
        child = dict(id="v", name="Demo 1", parent="root", relation="version", repo="lab/demo")
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            cache = packets.Cache(state / "cache", offline=True)
            cache.put("https://github.com/lab/demo", dict(ok=True, text=PAPER))
            common.write_jsonl(state / "benchmarks.jsonl", [dict(id="root", name="Demo"), child])
            parent = dict(id="root", include="no", judged_by={"prompt": "profile-4"})
            packet = packets.build(child, cache)
            row = store.stamp("profile", {"include": "yes"}, "local", None, "profile-4", packet)
            common.write_jsonl(state / "profiles.jsonl", [parent, row])
            self.assertEqual(queue.profile_due(state, cache, "profile-4"), [(child, "edition")])
            packet["family"] = "Demo"
            row = store.stamp("profile", {"include": "yes"}, "local", None, "profile-4", packet)
            common.write_jsonl(state / "profiles.jsonl", [parent, row])
            self.assertEqual(queue.profile_due(state, cache, "profile-4"), [])

    def test_push_rechecks_fresh_readme_without_charging_for_an_unchanged_document(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            cache = packets.Cache(state / "cache")
            bench = {"id": "b", "name": "Example", "repo": "lab/example"}
            url = "https://github.com/lab/example"
            date = common.today().isoformat()
            page = dict(ok=True, text=PAPER)
            cache.put(url, dict(page, fetched_at=date + "T00:00:00Z"))
            old = packets.build(bench, cache)
            before = dict(id="b", include="yes", release={"tasks": "not_released"},
                          judged_by={"prompt": "profile-4"}, read=old["read"], input=old["input"])
            common.write_jsonl(state / "benchmarks.jsonl", [bench])
            common.write_jsonl(state / "profiles.jsonl", [before])
            event = dict(repo=bench["repo"], pushed_at=date + "T00:00:01Z")
            common.write_jsonl(state / "signals.jsonl", [dict(id="b", github=event)])
            with patch.object(packets, "_repo", return_value=page) as fetch:
                queue.refresh(state, cache, 1)
            fetch.assert_called_once_with(bench["repo"])
            self.assertIsNone(queue.profile_reason(bench, before, "profile-4", cache))
            cache.put(url, dict(page, text=PAPER + "The questions are now released."))
            self.assertEqual(queue.profile_reason(bench, before, "profile-4", cache), "input")

    def test_daily_queue_keeps_room_for_other_sources(self):
        events = [({"id": f"push{i}"}, True, 14, "2026-10-01") for i in range(10)]
        release = ({"id": "release"}, False, 3, "2026-11-01")
        old = ({"id": "old"}, False, 14, "2026-01-01")
        checked = queue.select_refresh(events + [release, old], 4)
        self.assertCountEqual(checked, [*events[:2], release, old])
        due = [({"id": str(i)}, "edition") for i in range(12)] + [({"id": "a"}, "new")]
        self.assertEqual(queue.select_profiles(due), [*due[:queue.EDITION_LIMIT], due[-1]])
        self.assertEqual(queue.select_profiles(due, ids=["10"])[-2], due[10])
        self.assertEqual(queue.select_profiles(due, limit=8), due[:8])


class Comparability(unittest.TestCase):
    def test_only_unchanged_rows_carry_over_after_equivalence_review(self):
        st = fixture()
        b, old = st["by_id"]["demo"], st["profiles"]["demo"]
        m = priority.mentions(st, TODAY)
        _, rows = next(scores.batches(st, m, TODAY))
        st["score_reviews"] = {k: {"fields": {}} for k in rows}
        new = dict(old, design="Same test and grading, more detail.")
        st["profiles"]["demo"] = new

        def pending():
            return plan.score_queue(st, priority.mentions(st, TODAY), TODAY)["queued"]

        scores.carry_context(b, old, new, False)
        self.assertEqual(pending(), 5)
        scores.carry_context(b, old, new, True)
        self.assertEqual(pending(), 0)
        st["leaderboards"]["benchmarks"][0]["scores"][0]["score"] = 71
        self.assertEqual(pending(), 1)
        changed = dict(old, tasks_count=101)
        scores.carry_context(b, new, changed, True)
        self.assertNotEqual(scores.context_key(b, changed), scores.context_key(b, new))
        new["tasks_count"] = 101
        self.assertEqual(pending(), 5)

    def test_negative_or_missing_comparison_never_reuses_an_identical_summary(self):
        st = fixture()
        b, old = st["by_id"]["demo"], st["profiles"]["demo"]
        old["release"] = {"verifier": ["tests"]}
        old["best_reported"]["protocol"] = "one attempt"
        m = priority.mentions(st, TODAY)
        _, rows = next(scores.groups(st, m))
        st["score_reviews"] = {k: {"fields": {}} for k in rows}
        for same in (False, None):
            new = dict(old, best_reported=dict(old["best_reported"], protocol="ten attempts"))
            self.assertEqual(scores.target(b, old), scores.target(b, new))
            self.assertNotEqual(scores.comparison(b, old), scores.comparison(b, new))
            scores.carry_context(b, old, new, same)
            st["profiles"]["demo"] = new
            self.assertEqual(plan.score_queue(st, m, TODAY)["queued"], 5)
            again = dict(new, design="An editorial update")
            scores.carry_context(b, new, again, True)
            self.assertEqual(scores.context_key(b, again), scores.context_key(b, new))
        changed = dict(old, release={"verifier": ["human"]})
        scores.carry_context(b, old, changed, True)
        self.assertNotEqual(scores.context_key(b, old), scores.context_key(b, changed))

    def test_short_label_and_cited_revision(self):
        profile = good_profile()
        quote = "This revision replaces 15 tasks and introduces a new grader."
        text = PAPER + "\nTasks 70\n" + quote
        profile["tasks_count"] = 70
        profile["quotes"]["tasks_count"] = "Tasks 70"
        profile["edition"] = dict(name="Demo 2", kind="revision", change="New grading", quote=quote, source="paper")
        packet = dict(id="a", text=text, input="i", read={}, sections=[("paper", "https://example.org", 0, len(text))])
        clean, _ = schema.validate_profile(profile, text)
        stamped = store.stamp("profile", clean, "local", "reader", "profile-4", packet)
        self.assertEqual(stamped["tasks_count"], 70)
        self.assertEqual(stamped["edition"]["url"], "https://example.org")
        profile["edition"]["source"] = "page"
        clean, _ = schema.validate_profile(profile, text.replace("Tasks 70", "Tasks 700"))
        self.assertIsNone(clean["tasks_count"])
        self.assertNotIn("edition", store.stamp("profile", clean, "local", "reader", "profile-4", packet))

    def test_explicit_version_numbers_stay_with_their_edition(self):
        for title, label in [("Demo 1.1", "v1.1"), ("Demo-V1.1", "Demo test set (v1.1)")]:
            self.assertEqual(priority.match_edition(label, "demo", {title}), title)
            for other in ("v1.10", "v11", "11", "all 11 tasks"):
                self.assertIsNone(priority.match_edition(other, "demo", {title}))
        self.assertIsNone(priority.match_edition("v1.1", "demo", {"Demo 1.1", "Demo Pro 1.1"}))

    def test_full_and_short_release_names_route_to_the_same_edition(self):
        st = fixture()
        st["model_cards"]["benchmarks"] = []
        st["release_reports"] = []
        st["by_id"]["mini"].update(name="Demo 1.1", relation="version")
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True}, edition={"name": "Demo 1.1"})
        other = dict(st["by_id"]["mini"], id="other", name="Demo 11")
        st["benchmarks"].append(other)
        st["by_id"]["other"] = other
        st["profiles"]["other"] = dict(include="yes", read={"paper": True}, edition={"name": "Demo 11"})
        st["leaderboards"]["benchmarks"] = [dict(name="Demo", source="LLM Stats", url="https://example.org",
            scores=[result(90, version="v1.1"), result(80, version="Demo 1.1"), result(99, version="test set"),
                    result(64, version="Demo base split"), result(72, version="v11")])]
        parent, = priority.compute(st, TODAY)
        children = priority.edition_rows(st, priority.mentions(st, TODAY), TODAY)
        self.assertEqual(parent["score_pct"], 64)
        self.assertEqual(next(r["excluded"] for r in parent["score_evidence"] if r["score"] == 99), "edition unclear")
        self.assertCountEqual([r["pct"] for r in children["mini"]["score_evidence"]], [80, 90])
        self.assertEqual(children["other"]["score_pct"], 72)

    def test_version_found_by_reader_keeps_family_cache_and_requests_a_separate_review(self):
        st = fixture()
        st["by_id"]["mini"].update(name="Demo 1.1", relation="version")
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True}, edition={"name": "Demo 1.1"})
        st["model_cards"]["benchmarks"] = []
        st["release_reports"] = []
        st["leaderboards"]["benchmarks"] = [dict(name="Demo", source="LLM Stats",
            url="https://example.org", scores=[dict(model="A", score=90, quote="A scored 90% on v1.1")])]
        (_, rows), = scores.groups(st, priority.mentions(st, TODAY))
        parent_key, = rows
        st["score_reviews"][parent_key] = {"fields": {"version": "v1.1", "scope": "variant"}}
        m = priority.mentions(st, TODAY)
        (target, pending), = scores.pending_batches(st, m, TODAY)
        self.assertEqual(target["id"], "mini")
        self.assertNotIn(parent_key, pending)
        raw, = pending.values()
        self.assertNotIn("scope", raw)
        self.assertEqual(raw["quote"], "A scored 90% on v1.1")
        scores.apply_reviews(st, m)
        self.assertEqual(m["demo"]["scores"][0]["review_id"], parent_key)
        self.assertIsNone(priority.edition_rows(st, m, TODAY)["mini"]["score_pct"])

    def test_edition_rechecks_a_quoted_paper_result_from_the_family(self):
        st = fixture()
        st["by_id"]["mini"].update(name="Demo 1.1", relation="version")
        st["profiles"]["demo"]["best_reported"] = result(72, version="v1.1")
        m = priority.mentions(st, TODAY)
        _, child = queue.targets(st["benchmarks"], {}, m)
        self.assertEqual(packets.source_urls(child), ["https://example.org/paper"])
        self.assertNotIn("links", st["by_id"]["mini"])
        self.assertNotIn("mini", plan.score_queue(st, m, TODAY)["items"])
        self.assertNotIn("mini", priority.edition_rows(st, m, TODAY))
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True}, edition={"name": "Demo 1.1"})
        raw, = m["mini"]["scores"]
        self.assertEqual(raw["score"], 72)
        self.assertNotIn("scope", raw)
        self.assertEqual(plan.score_queue(st, m, TODAY)["items"]["mini"]["rows"], 1)
        self.assertIsNone(priority.edition_rows(st, m, TODAY)["mini"]["score_pct"])

    def test_edition_uses_attributed_description_only_without_own_documents(self):
        st = fixture()
        child = st["by_id"]["mini"]
        child.update(name="Demo 1.1", relation="version")
        url = "https://example.org/board"
        quote = "Demo 1.1 replaces 15 tasks with new data."
        board = dict(name="Demo 1.1", source="LLM Stats", url=url, scores=[dict(model="A", score=91)])
        st["leaderboards"]["benchmarks"] = [board]

        def targets():
            return list(queue.targets(st["benchmarks"], {}, priority.mentions(st, TODAY)))

        self.assertEqual(targets(), [st["by_id"]["demo"]])
        board["description"] = quote
        _, target = targets()
        packet = packets.build(target, packets.Cache(offline=True))
        self.assertTrue(packets.has_material(packet))
        self.assertNotIn("91", packet["text"])
        edition = dict(name="Demo 1.1", source="page", quote=quote)
        row = store.stamp("profile", {"edition": edition}, "local", None, "profile-4", packet)
        self.assertEqual(row["edition"]["url"], url)
        child["repo"] = "lab/demo"
        self.assertEqual(targets()[-1], child)

    def test_version_has_its_own_scores_and_does_not_add_another_candidate(self):
        st = fixture()
        st["by_id"]["mini"].update(relation="version", key="demolite")
        st["harbor_status"]["mini"] = {"evidence": [{"kind": "hub", "ref": "lab/demo", "family": True},
                                                   {"kind": "hub", "ref": "lab/demo-lite"}]}
        _, child = queue.targets(st["benchmarks"], st["harbor_status"])
        self.assertEqual(packets.page_links(child), ["https://hub.harborframework.com/datasets/lab/demo-lite"])
        st["profiles"]["demo"]["best_reported"] = result(61, version="Demo")
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True}, edition={"name": "Demo Lite"})
        st["leaderboards"]["benchmarks"].append(dict(name="Demo Lite", source="LLM Stats",
            url="https://example.org/board", scores=[result(89, version="Demo Lite")]))
        mentions = priority.mentions(st, TODAY)
        root, = priority.compute(st, TODAY)
        self.assertIsNone(root["score_pct"])
        self.assertTrue(any(r["excluded"] == "edition unclear" for r in root["score_evidence"]))
        self.assertEqual(priority.edition_rows(st, mentions, TODAY)["mini"]["score_pct"], 89)

    def test_higher_unconfirmed_result_is_visible_but_does_not_replace_the_winner(self):
        best, rows = scoring.select([result(9), result(84, scope="unknown"), result(99, measure=None),
                                     result(95, scope="subset"), result(100, setting="nonstandard")], 70)
        self.assertEqual(best["pct"], 9)
        self.assertEqual(scoring.follow_up(rows, best)["pct"], 84)
