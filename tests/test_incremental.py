import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from bp import common, plan, priority, scoring
from bp.judge import records, packets, queue, schema, scores, store
from tests.test_external_scores import TODAY, fixture
from tests.test_judge import PAPER, good_profile
from tests.test_scoring import result


class Refresh(unittest.TestCase):
    def test_edition_refresh_includes_new_sources_found_during_score_review(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            child = dict(id="v", name="Demo 1", parent="a", relation="version")
            common.write_jsonl(state / "benchmarks.jsonl", [dict(id="a", name="Demo"), child])
            common.write_jsonl(state / "profiles.jsonl", [dict(id="v", include="yes", edition=None)])
            url = "https://example.org/demo-1"
            mentions = {"v": {"scores": [dict(source="page", url=url)]}}
            with patch.object(priority, "mentions", return_value=mentions):
                plan = queue.refresh_plan(state, packets.Cache(state / "cache", offline=True))
            self.assertEqual([packets.source_urls(b) for b, *_ in plan], [[url]])

    def test_unconfirmed_edition_is_visible_without_booking_more_reviews(self):
        profile = dict(include="yes", input="original", read={"paper": True},
                       judged_by={"prompt": queue.PROFILE_VERSION}, edition=None)
        st = {"profiles": {"e": profile}, "by_id": {"e": {"name": "Edition", "parent": "root"}},
              "score_reviews": {}}
        result = plan.score_queue(st, {"e": {"scores": [{"score": 50}]}}, TODAY)
        self.assertEqual(result["unconfirmed_editions"], {"e": {"name": "Edition", "rows": 1}})
        self.assertEqual(result["queued"], 0)
        del profile["edition"]
        self.assertEqual(plan.score_queue(st, {}, TODAY)["unconfirmed_editions"], {})

    def test_new_repository_beats_cache_eviction_and_only_named_profiles_are_refreshed(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            cache = packets.Cache(state / "cache", offline=True)
            url = "https://example.org/project"
            old = dict(id="old", name="Old", repo="lab/old")
            new = dict(id="new", name="New", repo="lab/new", links=[{"url": url}])
            common.write_jsonl(state / "benchmarks.jsonl", [old, new])
            common.write_jsonl(state / "profiles.jsonl", [
                dict(id="old", include="yes", read={"pages": ["https://github.com/lab/old"]}),
                dict(id="new", include="yes", read={"pages": [url]})])
            common.write_jsonl(state / "signals.jsonl", [dict(id="old", github={"pushed": "2026-12-10"})])
            self.assertEqual(queue.refresh_plan(state, cache)[0][0], new)
            self.assertEqual(queue.refresh_plan(state, cache, only=set()), [])
            self.assertEqual(queue.refresh_plan(state, cache, only={"old"})[0][0], old)
            self.assertFalse(queue.new_sources(new, {"read": {"pages": [url], "missing": ["https://github.com/lab/new"]}}))
            self.assertEqual(queue.profile_due(state, cache, "profile-4", restricted=True), [])
            due = queue.profile_due(state, cache, "profile-4", ["new"], restricted=True)
            self.assertEqual([b["id"] for b, _ in due], ["new"])

    def test_edition_inherits_only_its_own_repository_and_protocol(self):
        parent = dict(id="r", name="Demo", repo="lab/demo-2")
        v2 = dict(id="a", name="Demo 2.0", parent="r", relation="version")
        v3 = dict(v2, id="b", name="Demo 3")
        entry = dict(url="https://example.org/board", name=v2["name"], context="Protocol", scores=[])
        direct = {"pages": {entry["url"]: {"data": [entry]}}}
        mentions = {"b": {"scores": [{"context_url": "https://example.org/3", "context": "Version 3"}]}}
        def targets():
            return list(queue.targets([parent, v2, v3], {}, mentions, direct))
        root, own, sibling = targets()
        self.assertEqual(root, dict(parent, related_evaluations=["Demo 2.0", "Demo 3"]))
        self.assertIn("Demo 2.0, Demo 3", packets.build(root, packets.Cache(offline=True))["text"])
        self.assertEqual(own["repo"], parent["repo"])
        self.assertIn(entry["url"], own["edition_descriptions"])
        self.assertEqual(packets.source_urls(sibling), ["https://example.org/3"])
        entry["scores"].append({"score": 42})
        self.assertEqual(targets()[1], own)

    def test_edition_paper_keeps_the_shared_results_page(self):
        board = "https://example.org/results"
        parent = dict(id="r", name="Demo", repo="lab/demo", links=[
            {"kind": "web", "url": "https://raw.githubusercontent.com/lab/other/main/README.md"},
            {"kind": "paper", "url": "https://example.org/original.pdf"},
            {"kind": "web", "url": board},
        ])
        edition = dict(id="v", name="Demo 2", parent="r", relation="version", arxiv="2501.12345")
        hub = {"v": {"evidence": [{"kind": "hub", "ref": "lab/demo-2"}]}}
        _, target = queue.targets([parent, edition], hub)
        paper = "https://arxiv.org/abs/2501.12345"
        listing = "https://hub.harborframework.com/datasets/lab/demo-2"
        self.assertEqual(packets.page_links(target), [listing, board])
        self.assertTrue(queue.new_sources(target, {"read": {"pages": [paper, listing]}}))
        self.assertFalse(queue.new_sources(target, {"read": {"pages": [paper, listing, board]}}))

    @patch.object(queue, "UPGRADE_LIMIT", 3)
    def test_failed_rechecks_yield_the_daily_slots_without_losing_the_old_profiles(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            cache = packets.Cache(state / "cache", offline=True)
            benches = [dict(id=str(i), name=f"Demo {i}", repo=f"lab/demo{i}") for i in range(6)]
            rows = [dict(id=b["id"], input="old", include="yes", judged_by={"prompt": "profile-4"},
                         read={"readme": True}) for b in benches]
            common.write_jsonl(state / "benchmarks.jsonl", benches)
            common.write_jsonl(state / "profiles.jsonl", rows)

            def selected(day, **kwargs):
                due = queue.profile_due(state, cache, queue.PROFILE_VERSION, today=TODAY + timedelta(days=day), **kwargs)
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

    def test_failures_do_not_monopolize_push_and_cold_cache_slots(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            cache = packets.Cache(state / "cache")
            benches = [dict(id="repo", name="Repo", repo="lab/repo"), dict(id="paper", name="Paper", arxiv="2611.00001")]
            common.write_jsonl(state / "benchmarks.jsonl", benches)
            common.write_jsonl(state / "profiles.jsonl", [dict(id=b["id"], include="yes") for b in benches])
            common.write_jsonl(state / "signals.jsonl", [dict(id="repo", github=dict(repo="lab/repo", pushed_at="2026-11-30"))])
            url = "https://github.com/lab/repo"
            cache.put(url, dict(ok=True, text=PAPER, fetched="2026-11-01", fetched_at="2026-11-01T00:00:00Z"))
            cache.put("https://arxiv.org/abs/2611.00001", dict(ok=True, fetched="2026-11-20", text=PAPER))
            with patch.object(common, "today", return_value=TODAY):
                self.assertEqual(queue.refresh_plan(state, cache)[1][3], "2026-11-20")
                with patch.object(packets, "_repo", side_effect=common.FetchError(url, 503, "busy")) as fetch:
                    queue.refresh(state, cache, 1)
                    packets.build(benches[0], cache, repo_changed=True)
                    fetch.assert_called_once()
                self.assertEqual([b["id"] for b, *_ in queue.refresh_plan(state, cache)], ["paper"])
                self.assertEqual((cache.get(url)["text"], cache.get(url)["fetched"]), (PAPER, "2026-11-01"))
            with patch.object(common, "today", return_value=TODAY + timedelta(days=packets.FAILED_DAYS)):
                self.assertEqual(queue.refresh_plan(state, cache)[0][0]["id"], "repo")


class Comparability(unittest.TestCase):
    def test_score_review_tracks_the_evaluation_not_unrelated_edits(self):
        st = fixture()
        _, rows = next(scores.batches(st, priority.mentions(st, TODAY), TODAY))
        st["score_reviews"] = {k: {"fields": {}} for k in rows}
        old = st["profiles"]["demo"]

        def pending(**changes):
            st["profiles"]["demo"] = dict(old, **changes)
            return plan.score_queue(st, priority.mentions(st, TODAY), TODAY)["queued"]

        self.assertEqual(pending(highlight="Shorter description."), 0)
        self.assertEqual(pending(design="New test setup"), len(rows))
        self.assertEqual(pending(tasks_count=101), len(rows))
        self.assertEqual(pending(quotes={"verifier": "Different rubric"}), len(rows))
        self.assertEqual(pending(best_reported=result(12, protocol="Human tools")), 0)
        self.assertEqual(pending(judged_by={"prompt": "superseded"}), 0)
        self.assertIsNone(priority.decide(st["by_id"]["demo"], st["profiles"]["demo"], None,
                                         None, None, ({}, set()), TODAY)["level"])

    def test_short_label_and_cited_revision(self):
        profile = good_profile()
        quote = "This revision replaces 15 tasks and introduces a new grader."
        text = PAPER + "\nTasks 70\n" + quote
        profile["tasks_count_id"] = "n7"
        profile["edition"] = dict(name="Demo 2 (build 4)", kind="revision", change="New grading")
        packet = dict(id="a", text=text, input="i", read={}, sections=[("paper", "https://example.org", 0, len(text))])
        data = records.passages(records.documents(text, packet["sections"]))["s1"]["passages"]
        profile["refs"]["edition"] = [k for k, v in data.items() if v == quote]
        clean, _ = schema.validate_profile(profile, text, sections=packet["sections"])
        stamped = store.stamp("profile", clean, "local", "reader", queue.PROFILE_VERSION, packet)
        self.assertEqual(stamped["tasks_count"], 70)
        self.assertEqual(stamped["edition"]["url"], "https://example.org")
        self.assertEqual(stamped["edition"]["quote"], quote)
        profile["refs"]["edition"] = ["s2.1"]
        clean, errors = schema.validate_profile(profile, text, sections=packet["sections"])
        self.assertIsNone(clean)
        self.assertIn("unknown passage", errors[0])

    def test_explicit_version_numbers_stay_with_their_edition(self):
        self.assertEqual(priority.match_edition("Demo-v2", "Demo", {"Demo 2.0"}), "Demo 2.0")
        self.assertIsNone(priority.match_edition("Demo-v2.0-Preview", "Demo", {"Demo 2"}))
        self.assertIsNone(priority.match_edition("Demo v2", "Demo", {"Demo 3 Preview v2"}))
        self.assertIsNone(priority.match_edition("v2", "Demo", {"Demo 2.0", "Demo 3 Preview v2"}))
        self.assertEqual(priority.match_edition("Demo Pro (v2.0)", "Demo", {"Demo 2", "Demo Pro 2"}), "Demo Pro 2")
        self.assertIsNone(priority.match_edition("Demo Pro test set (v2)", "Demo", {"Demo 2"}))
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
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True},
                                       judged_by={"prompt": queue.PROFILE_VERSION}, edition={"name": "Demo 1.1"})
        other = dict(st["by_id"]["mini"], id="other", name="Demo 11")
        st["benchmarks"].append(other)
        st["by_id"]["other"] = other
        st["profiles"]["other"] = dict(include="yes", read={"paper": True},
                                       judged_by={"prompt": queue.PROFILE_VERSION}, edition={"name": "Demo 11"})
        st["leaderboards"]["benchmarks"] = [dict(name="Demo", source="LLM Stats", url="https://example.org",
            scores=[result(90, version="v1.1"), result(80, version="Demo 1.1"), result(99, version="test set", scope="unknown"),
                    result(64, version="Demo base split"), result(72, version="v11")])]
        parent, = priority.compute(st, TODAY)
        children = priority.edition_rows(st, priority.mentions(st, TODAY), TODAY)
        self.assertEqual(parent["score_pct"], 64)
        self.assertEqual(next(r["excluded"] for r in parent["score_evidence"] if r["score"] == 99), "incomplete evidence")
        self.assertCountEqual([r["pct"] for r in children["mini"]["score_evidence"]], [80, 90])
        self.assertEqual(children["other"]["score_pct"], 72)

    def test_shared_release_gets_both_sources_with_separate_scope_reviews(self):
        st = fixture()
        st["by_id"]["mini"].update(name="Demo 1.1", relation="version")
        st["profiles"]["demo"]["edition"] = {"name": "Demo 1.1"}
        st["profiles"]["mini"] = dict(st["profiles"]["demo"], tasks_count=20)
        st["model_cards"]["benchmarks"] = []
        st["release_reports"] = []
        st["leaderboards"]["benchmarks"] = [
            dict(name=name, source="LLM Stats", url=url, description="Demo 1.1 results",
                 scores=[dict(model="A", score=score)])
            for name, url, score in (("Demo", "family", 70), ("Demo 1.1", "version", 90))]
        keys = {target["id"]: {row["url"]: key for key, row in rows.items()}
                for target, rows in scores.groups(st, priority.mentions(st, TODAY))}
        self.assertEqual(set(keys["demo"]), {"family", "version"})
        self.assertEqual(set(keys["mini"]), {"version"})
        self.assertNotEqual(keys["demo"]["version"], keys["mini"]["version"])
        st["score_reviews"][keys["demo"]["family"]] = {
            "fields": dict(scope="overall", version="Demo 1.1", edition_id="mini")}
        ment = priority.mentions(st, TODAY)
        self.assertEqual({r["url"] for r in ment["mini"]["scores"]}, {"family", "version"})
        self.assertTrue(all("scope" not in r for r in ment["mini"]["scores"]))
        st["profiles"]["demo"]["edition"] = {"name": "Demo 1.0"}
        parent, _ = scores.groups(st, priority.mentions(st, TODAY))
        self.assertEqual([r["url"] for r in parent[1].values()], ["family"])

    def test_unconfirmed_results_accumulate_separately_from_unavailable_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            common.write_jsonl(state / "score_sources.jsonl", [
                dict(id="demo", documents=[{"input": "extra"}], missed=["a", "b", "a"])])
            st = fixture()
            saved = priority.load(state)
            st.update(score_sources=saved["score_sources"], missed_sources=saved["missed_sources"])
        st["profiles"]["demo"].update(refs={}, input="paper")
        mentions = {"demo": {"scores": []}}
        for i, (_, group) in enumerate(scores.groups(st, mentions), 1):
            key, = group
            st["score_reviews"][key] = {"fields": {"results": [], "unresolved": list(range(i))}}
        work = plan.score_queue(st, mentions, TODAY)
        self.assertEqual(work["queued"], 0)
        self.assertEqual(work["unresolved"]["demo"]["rows"], 3)
        self.assertEqual(work["unavailable_sources"]["demo"]["rows"], 2)

    def test_new_run_in_a_reviewed_column_only_queues_changed_cells(self):
        st = fixture()
        row = dict(source="leaderboard", url="board", model="A", score=64)
        ment = {"demo": {"scores": [row, dict(row, model="B")]}}
        _, group = next(scores.groups(st, ment))
        st["score_reviews"] = {k: {"fields": {}} for k in group}
        self.assertEqual(plan.score_queue(st, ment, TODAY)["reused"], 2)
        ment["demo"]["scores"].append(dict(row, model="C"))
        work = plan.score_queue(st, ment, TODAY)
        self.assertEqual((work["queued"], work["reused"], work["batches"]), (1, 2, 1))
        (_, pending), = scores.pending_batches(st, ment, TODAY)
        self.assertEqual([r["model"] for r in pending.values()], ["C"])
        for item in ment["demo"]["scores"]:
            item["context"] = "Revised protocol"
        work = plan.score_queue(st, ment, TODAY)
        self.assertEqual((work["queued"], work["reused"], work["batches"]), (3, 0, 1))

    def test_version_found_by_reader_keeps_family_cache_and_requests_a_separate_review(self):
        st = fixture()
        st["by_id"]["mini"].update(name="Demo 1.1", relation="version")
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True},
                                       judged_by={"prompt": queue.PROFILE_VERSION}, edition={"name": "Demo 1.1"})
        st["model_cards"]["benchmarks"] = []
        st["release_reports"] = []
        st["leaderboards"]["benchmarks"] = [dict(name="Demo", source="LLM Stats",
            url="https://example.org", scores=[dict(model="A", score=90, quote="A scored 90% on v1.1")])]
        (_, rows), = scores.groups(st, priority.mentions(st, TODAY))
        parent_key, = rows
        st["score_reviews"][parent_key] = {"fields": {"version": "v1.1 (tool build 2)", "scope": "variant", "edition_id": "mini"}}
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
        st["profiles"]["demo"].update(refs={}, input="paper")
        _, source = next(scores.groups(st, priority.mentions(st, TODAY)))
        key, = source
        decision = result(72, version="v1.1", scope="variant", edition_id="mini",
                          raw_value="72%", unit="fraction")
        st["score_reviews"][key] = {"fields": {"results": [decision]}}
        m = priority.mentions(st, TODAY)
        _, child = queue.targets(st["benchmarks"], {}, m)
        self.assertEqual(packets.source_urls(child), ["https://example.org/paper"])
        self.assertNotIn("links", st["by_id"]["mini"])
        self.assertNotIn("mini", plan.score_queue(st, m, TODAY)["items"])
        self.assertNotIn("mini", priority.edition_rows(st, m, TODAY))
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True},
                                       judged_by={"prompt": queue.PROFILE_VERSION}, edition={"name": "Demo 1.1"})
        raw, = m["mini"]["scores"]
        self.assertEqual(raw["score"], 72)
        self.assertEqual(raw["unit"], "percent")
        self.assertEqual(decision["unit"], "fraction")
        self.assertNotIn("scope", raw)
        self.assertEqual(plan.score_queue(st, m, TODAY)["items"]["mini"]["rows"], 1)
        self.assertIsNone(priority.edition_rows(st, m, TODAY)["mini"]["score_pct"])

    def test_edition_rechecks_a_plain_number_without_inheriting_the_family_unit(self):
        st = fixture()
        st["by_id"]["mini"].update(name="Demo 1.1", relation="version")
        st["profiles"]["demo"].update(refs={}, input="paper", best_reported=None)
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True},
                                      judged_by={"prompt": queue.PROFILE_VERSION}, edition={"name": "Demo 1.1"})
        st["model_cards"]["benchmarks"] = []
        st["leaderboards"]["benchmarks"] = []
        st["release_reports"] = []
        (_, family), = scores.groups(st, priority.mentions(st, TODAY))
        key, = family
        cell = result(0.8, version="v1.1", raw_value="0.8", quote="Demo v1.1: 0.8")
        st["score_reviews"][key] = {"fields": {"results": [cell]}}
        (target, rows), = scores.pending_batches(st, priority.mentions(st, TODAY), TODAY)
        self.assertEqual(target["id"], "mini")
        (key, raw), = rows.items()
        fields = scores.decision(raw, dict(cell, unit="fraction"), target)
        self.assertNotIn("raw_unit", fields)
        st["score_reviews"][key] = {"fields": fields}
        priority.prepare_scores(st, priority.mentions(st, TODAY), TODAY)
        self.assertNotIn("demo", st["best_results"])
        self.assertEqual(st["best_results"]["mini"]["pct"], 80)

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

        self.assertEqual(targets(), [dict(st["by_id"]["demo"], related_evaluations=["Demo 1.1"])])
        board["description"] = quote
        _, target = targets()
        packet = packets.build(target, packets.Cache(offline=True))
        self.assertTrue(packets.has_material(packet))
        self.assertNotIn("91", packet["text"])
        answer = dict(include="yes", problem="New test", highlight="New data", release={},
                      edition={"name": "Demo 1.1"}, refs={"edition": ["s1.1"]})
        clean, _ = schema.validate_profile(answer, packet["text"], sections=packet["sections"])
        row = store.stamp("profile", clean, "local", None, queue.PROFILE_VERSION, packet)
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
        st["profiles"]["demo"]["best_reported"] = result(61, version="Demo", scope="unknown")
        st["profiles"]["mini"] = dict(include="yes", read={"paper": True},
                                       judged_by={"prompt": queue.PROFILE_VERSION}, edition={"name": "Demo Lite"})
        st["leaderboards"]["benchmarks"].append(dict(name="Demo Lite", source="LLM Stats",
            url="https://example.org/board", scores=[result(89, version="Demo Lite")]))
        mentions = priority.mentions(st, TODAY)
        root, = priority.compute(st, TODAY)
        self.assertIsNone(root["score_pct"])
        self.assertTrue(any(r["excluded"] == "incomplete evidence" for r in root["score_evidence"]))
        self.assertEqual(priority.edition_rows(st, mentions, TODAY)["mini"]["score_pct"], 89)

    def test_higher_unconfirmed_result_is_visible_but_does_not_replace_the_winner(self):
        best, rows = scoring.select([result(9), result(84, scope="unknown"), result(99, measure=None),
                                     result(95, scope="subset"), result(100, setting="nonstandard")], 70)
        self.assertEqual(best["pct"], 9)
        self.assertEqual(scoring.follow_up(rows, best)["pct"], 84)
        self.assertEqual(scoring.follow_up(rows[1:], None)["pct"], 84)
        self.assertIsNone(scoring.follow_up(rows[2:], None))
