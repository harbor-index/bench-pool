"""Evidence, edition boundaries and research priority across stages."""

import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common, priority, resolve
from bp.judge import api, packets, queue, records, schema, scores, series, store, verify
from bp.judge.reader import Reader
from tests.test_external_scores import TODAY, fixture, judgment
from tests.test_judge import PAPER, good_profile


class Research(unittest.TestCase):
    def test_qualified_number_must_match_its_passage(self):
        values = {"n1": ("s1.2", "64"), "n2": ("s1.3", "82")}
        for key in ("n1", "s1.2:n1"):
            self.assertEqual(records.count({"size": key}, "size", values), ("s1.2", 64))
        for key in ("s1.3:n1", "s1.2", "64", "s1.2:n3", ":n1", None):
            with self.assertRaises(ValueError):
                records.count({"size": key}, "size", values)

    def test_magnitude_abbreviations_cannot_supply_partial_counts(self):
        values = {}
        line = "The 12K examples include 1.2K test items. The table lists 1,193 items and 70.2% accuracy."
        records.mark_numbers({"s1.1": line}, values)
        self.assertEqual(list(values.values()), [("s1.1", "1193"), ("s1.1", "70.2%")])

    def test_restore_sources_only_for_identical_input(self):
        bench = dict(id="a", name="Demo", edition_descriptions={"https://example.org/a": PAPER})
        packet = packets.build(bench, packets.Cache(offline=True))
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            digest = packet["input"]
            self.assertIsNone(records.sources(state, digest, dict(bench, name="Other")))
            restored = records.sources(state, digest, bench)
            self.assertEqual(restored["s1"]["url"], "https://example.org/a")
            self.assertEqual(records.sources(state, digest), restored)

    def test_profile_and_research_share_source_ids(self):
        change = "An independent evaluator now checks each submitted workbook."
        a, b = "https://example.org/a", "https://example.org/b"
        bench = dict(id="a", name="Demo 2", edition_descriptions={a: change, b: change + "\n" + PAPER})
        packet = packets.build(bench, packets.Cache(offline=True))
        self.assertIn("[s2]", packet["text"])
        row = good_profile("a")
        row["refs"] = {k: ["s2." + str(int(v[0][3:]) + 1)] for k, v in row["refs"].items()}
        row["refs"]["edition"] = ["s1.1"]
        row["edition"] = dict(name="Demo 2", kind="revision")
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            saved, _ = store.profile(state, packet, row, "local", "test", queue.PROFILE_VERSION, None)
            docs = records.sources(state, packet["input"])
            self.assertEqual(saved["edition"]["url"], docs["s1"]["url"])
            self.assertEqual(saved["evidence"]["verifier"], [docs["s2"]["url"]])
            self.assertIn("workbook", saved["quotes"]["verifier"])
            self.assertEqual(verify.citations({"design": ["s1.1"]}, records.passages(docs))["design"]["quote"], change)

    def test_source_ids_keep_gaps_and_identical_passages_distinct(self):
        text = "A grading rule."
        docs = records.documents(text, [(kind, str(i), 0, len(text))
                                       for i, kind in enumerate(("readme", "files", "page"))])
        sources = records.passages(docs)
        self.assertEqual(records.citation(sources, ["s3.1"])["urls"], ["2"])
        for ref in ("s2.1", "s1.0", "s1.1.2"):
            with self.assertRaises(ValueError):
                records.citation(sources, [ref])

    def test_reconsider_rejected_leads_when_material_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            path = state / "candidates.jsonl"
            board = dict(rid="a", origin="leaderboard", title="Benchmark", summary="Scoring",
                         links=[dict(url="https://example.org/method")])
            paper = dict(rid="b", origin="paper", title="Method", summary="Abstract")
            common.write_jsonl(path, [board, paper], key="rid")
            rows = [dict(id=rid, bench=False) for rid in ("a", "b")]
            common.write_jsonl(state / "screen.jsonl", rows)
            self.assertEqual(queue.screen_due(path, state), [board])
            for row, candidate in zip(rows, (board, paper)):
                row["input"] = common.digest(queue.screen_text(candidate))
            common.write_jsonl(state / "screen.jsonl", rows)
            self.assertFalse(queue.screen_due(path, state))
            paper.update(summary="Full benchmark protocol")
            common.write_jsonl(path, [board, paper], key="rid")
            self.assertEqual(queue.screen_due(path, state), [paper])
            self.assertFalse(queue.screen_due(path, state, ["a"], restricted=True))

    def test_missing_passages_are_marked_for_source_recovery(self):
        profile, errors = schema.validate_profile(good_profile(), PAPER, sections=[])
        self.assertIsNone(profile)
        self.assertIn("unknown passage", errors[0])

    def test_old_quotes_without_an_input_need_profiling_first(self):
        st = fixture()
        bench = st["by_id"]["demo"]
        profile = st["profiles"]["demo"]
        profile.update(quotes={"design": "A supported fact."}, evidence={"design": ["doc"]})
        self.assertTrue(queue.migration_due(bench, profile))
        self.assertFalse(verify.pending(st))
        profile.update(input="material", quotes={}, evidence={})
        self.assertFalse(queue.migration_due(bench, profile))
        self.assertEqual(verify.pending(st), [bench])

    def test_evaluation_and_collection_are_separate_and_shared(self):
        answer = good_profile("d")
        answer.update(tasks_count_id="n4", collection_count_id="n1", evaluation="Held-out workbooks are scored once.")
        answer["refs"].update(evaluation=["s1.4"])
        profile, notes = schema.validate_profile(answer, PAPER, sections=[("paper", "doc", 0, len(PAPER))])
        self.assertIsNotNone(profile, notes)
        bench = dict(id="d", name="Demo")
        material = verify.material(bench, profile)
        comparison = scores.comparison(bench, profile)
        for field in ("tasks_count", "collection_count", "evaluation"):
            self.assertEqual(material["scope"][field], profile[field])
            self.assertEqual(comparison[field], profile[field])
        other = dict(profile, evaluation="A different track")
        self.assertNotEqual(verify.fingerprint(material), verify.fingerprint(verify.material(bench, other)))
        self.assertNotEqual(scores.comparison(bench, other), comparison)
        answer.update(tasks_count_id=None)
        profile, _ = schema.validate_profile(answer, PAPER, sections=[("paper", "doc", 0, len(PAPER))])
        self.assertIsNone(profile["tasks_count"])
        self.assertEqual(profile["collection_count"], 120)

    def test_many_passages_preserve_each_source(self):
        docs = {"s1": dict(url="a", kind="paper", text=PAPER),
                "s2": dict(url="b", kind="page", text="Check both columns.")}
        proof = records.citation(records.passages(docs), ["s1.3", "s2.1"])
        self.assertEqual(proof["urls"], ["a", "b"])
        self.assertIn("workbook", proof["quote"])
        self.assertIn("Check both columns.", proof["quote"])

    def test_table_excerpts_retain_separate_counts_and_numeric_boundaries(self):
        values = {}
        records.mark_numbers({"row": "Matched pairs   changed 6  stable 20  skipped 12"}, values)
        self.assertEqual(list(values.values()), [("row", "6"), ("row", "20"), ("row", "12")])

    def test_long_passages_and_explanations_keep_the_qualifying_detail(self):
        change = "A revised procedure " + "preserves the original work and " * 12 + "changes the grading rule."
        sources = records.passages({"s1": {"kind": "paper", "url": "doc", "text": change}})
        review = verify.validate(dict(stars=3, saturation="The run covered one split.",
                                      evidence={"design": ["s1.1"], "verifier": ["s1.1"]},
                                      note=change), {}, sources)
        self.assertEqual(review["evidence"]["design"]["quote"], change)
        self.assertEqual(review["note"], change)

    def test_reader_sets_priority_even_with_a_local_limitation(self):
        sources = records.passages({"s1": dict(kind="paper", url="doc", text=PAPER)})
        answer = dict(note="The source documents a useful comparison and a local grading issue.",
                      saturation="Current performance is unknown.",
                      evidence={"design": ["s1.2"], "limitation": ["s1.3"]})
        for stars, level in [(4, "critical"), (3, "high"), (2, "medium"), (1, "low")]:
            review = verify.validate(dict(answer, stars=stars), {}, sources)
            self.assertEqual(verify.level(review), level)
        with self.assertRaisesRegex(ValueError, "missing evidence"):
            verify.validate(dict(answer, stars=None), {}, sources)
        review = verify.validate(dict(answer, stars=None, gap="What counts as success?"), {}, sources)
        self.assertIsNone(verify.level(review))

    def test_priority_requires_a_rating_or_an_explicit_null_and_citations(self):
        sources = records.passages({"s1": dict(kind="paper", url="doc", text=PAPER)})
        answer = dict(note="The work is described.", evidence={"design": ["s1.2"]})
        for change in [{}, {"stars": True}, {"stars": 0}, {"stars": 5}, {"stars": "4"}]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "stars"):
                verify.validate({**answer, **change}, {}, sources)
        with self.assertRaisesRegex(ValueError, "cite"):
            verify.validate(dict(answer, stars=3, evidence={}), {}, sources)

    def test_wait_for_this_editions_scores_before_rating_or_comparing(self):
        st = fixture()
        st["profiles"]["demo"]["input"] = "current"
        st["profiles"]["mini"] = dict(st["profiles"]["demo"], edition={"name": "Small"})
        mentions = priority.mentions(st, TODAY)
        batches = scores.pending_batches(st, mentions, TODAY)
        st["score_reviews"] = {key: {"fields": {"measure": "unknown"}}
                               for target, rows in batches if target["id"] == "mini" for key in rows}
        priority.prepare_scores(st, mentions, TODAY)
        self.assertEqual(st["pending_scores"], {"demo"})
        self.assertEqual(verify.pending(st), [st["by_id"]["mini"]])
        st["score_reviews"].update({key: {"fields": {"measure": "unknown"}} for _, rows in batches for key in rows})
        priority.prepare_scores(st, priority.mentions(st, TODAY), TODAY)
        self.assertFalse(st["pending_scores"])
        self.assertEqual(len(verify.pending(st)), 3)

    def test_unversioned_work_remains_eligible_when_editions_are_added(self):
        st = fixture()
        profile = st["profiles"]["demo"]
        profile.update(input="doc", populations={})
        self.assertEqual(series.directories(st), set())
        st["profiles"]["mini"] = dict(profile, edition={"name": "Mini"})
        self.assertEqual(series.directories(st), {"demo"})
        profile["populations"] = {"main": {"name": "Public set"}}
        self.assertEqual(series.directories(st), set())
        profile.update(edition={"name": "Initial release"}, populations={})
        self.assertEqual(series.directories(st), set())

    def test_new_edition_reopens_only_the_family_comparison(self):
        st = fixture()
        st["profiles"]["demo"].update(input="source", quotes={"design": "Work with a shared document."})
        bench, child = st["benchmarks"]
        current = {"fingerprint": verify.fingerprint(verify.target_for(bench, st))}
        st["reviews"] = {"demo": current}
        self.assertFalse(verify.pending(st))
        st["profiles"]["mini"] = dict(st["profiles"]["demo"], input="new", edition={"name": child["name"]})
        new, family = verify.pending(st)
        self.assertIs(new, child)
        self.assertIs(verify.current(st, bench), current)
        self.assertEqual(family["members"], ["demo", "mini"])
        self.assertEqual(verify.pending(st, ["elsewhere"]), [])
        st["reviews"]["mini"] = {"fingerprint": verify.fingerprint(verify.target_for(child, st))}
        st["series"] = {"demo": dict(fingerprint=family["fingerprint"], editions={"demo": {}, "mini": {}})}
        self.assertFalse(verify.pending(st))
        st["best_results"] = {"mini": {"pct": 81, "model": "Model B", "agent": "Agent A"}}
        due = verify.pending(st)
        self.assertEqual(due[0], child)
        self.assertNotEqual(due[1]["fingerprint"], family["fingerprint"])
        self.assertNotIn("stars", due[1]["message"])
        self.assertIn("Model B", due[1]["message"])
        self.assertIn("Agent A", due[1]["message"])

    def test_series_references_are_complete_and_direct(self):
        def row(sample):
            return {"sample": sample, "reason": "Documented change."}
        ids = ["one", "two"]
        for choices in [{"one": row("one")}, {"one": row("three"), "two": row("two")},
                        {"one": row("two"), "two": row("two")},
                        {"one": dict(row("two"), same_work=True), "two": dict(row("one"), same_work=True)}]:
            with self.assertRaises(ValueError):
                series.validate({"editions": choices}, ids)
        for first in (row(None), row("one"), dict(row("two"), same_work=False)):
            choices = {"one": first, "two": row("two")}
            self.assertEqual(series.validate({"editions": choices}, ids), choices)


class SourceReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.st = fixture()
        self.bench = self.st["by_id"]["demo"]
        self.finding = "With identical files, only the different currency changed the payment."
        self.text = PAPER + "a" * 27000 + "\n" + self.finding + "\n" + "b" * 15000
        self.packet = dict(id="demo", name="Demo", text=self.text, read={"paper": True},
                           input=common.digest(self.text), sections=[("paper", "doc", 0, len(self.text))])
        answer = good_profile("demo")
        doc = records.passages(records.documents(self.text, self.packet["sections"]))["s1"]["passages"]
        finding = next(k for k, v in doc.items() if v == self.finding)
        answer["refs"]["design"].append(finding)
        profile, _ = store.profile(self.state, self.packet, answer, "local", "mock", *queue.prompt("profile"))
        self.st["profiles"]["demo"] = profile
        self.answer = dict(stars=4,
                           saturation="Strong models still fail on ordinary payments.",
                           note="An incorrect payment changes the balance. The comparison isolates currency errors.",
                           evidence={"design": ["s1.2"], "verifier": ["s1.3"], "results": [finding]})

    def events(self, stage):
        with gzip.open(records.directory(self.state) / f"{stage}.jsonl.gz", "rt") as stream:
            return [json.loads(line) for line in stream]

    def test_design_uses_original_passages_without_unreviewed_results(self):
        check, = self.events("profile-checks")
        self.assertIn("verifier", check["validated"]["quotes"])
        reader = Reader("verify", verify.SYSTEM, state=self.state, waits=[])
        with patch.object(api, "complete", return_value="<think>private</think>" + json.dumps(self.answer)):
            review = verify.assess(self.bench, self.st, reader)
        initial, = self.events("verify")
        request = json.loads(initial["request"])
        self.assertEqual(request["as_of"], common.today().isoformat())
        self.assertEqual(request["target"], records.target(self.st["by_id"]["demo"], self.st["profiles"]["demo"]))
        self.assertIn(self.finding, initial["request"])
        self.assertNotIn("32.5%", initial["request"])
        self.assertIn("32.5%", records.sources(self.state, self.packet["input"])["s1"]["text"])
        self.assertEqual(request["grading"], self.st["profiles"]["demo"]["release"].get("verifier_note"))
        self.assertIsNone(request["best"])
        self.assertNotIn("highlight", initial["request"])
        self.assertNotIn("peers", request)
        self.assertEqual(json.loads(initial["answer"]), self.answer)
        final, = self.events("verify-checks")
        self.assertEqual(final["request_id"], initial["request_id"])
        self.assertEqual(final["priority"], "critical")
        self.assertEqual(review["evidence"]["verifier"]["urls"], ["doc"])
        self.st["reviews"] = {"demo": review}
        self.st["profiles"]["demo"]["evidence"] = {}
        self.assertIs(verify.current(self.st, self.bench), review)
        self.st["profiles"]["demo"]["input"] = "different"
        self.assertIsNone(verify.current(self.st, self.bench))

    def test_changes_in_the_confirmed_result_or_grading_reopen_research(self):
        reader = Reader("verify", verify.SYSTEM, state=self.state, waits=[])
        self.st["best_results"] = {"demo": {"pct": 87, "metric": "accuracy"}}
        with patch.object(api, "complete", return_value=json.dumps(self.answer)):
            review = verify.assess(self.bench, self.st, reader)
        self.st["reviews"] = {"demo": review}
        self.assertEqual(json.loads(self.events("verify")[0]["request"])["best"]["pct"], 87)
        self.assertIs(verify.current(self.st, self.bench), review)
        self.st["best_results"]["demo"]["pct"] = 89
        self.assertIsNone(verify.current(self.st, self.bench))
        self.st["best_results"]["demo"]["pct"] = 87
        self.st["profiles"]["demo"]["release"]["verifier_note"] = "Scored by a different rule."
        self.assertIsNone(verify.current(self.st, self.bench))

    def test_later_measurement_changes_the_review_without_replacing_best(self):
        self.st["best_results"] = {"demo": {"pct": 92}}
        reader = Reader("verify", verify.SYSTEM, state=self.state, waits=[])
        with patch.object(api, "complete", return_value=json.dumps(self.answer)):
            self.st["reviews"] = {"demo": verify.assess(self.bench, self.st, reader)}
            self.st["recent_results"] = {"demo": {"latest_result": {"pct": 83}}}
            self.assertIsNone(verify.current(self.st, self.bench))
            verify.assess(self.bench, self.st, reader)
        request = json.loads(self.events("verify")[-1]["request"])
        self.assertEqual((request["best"]["pct"], request["recent"]["latest_result"]["pct"]), (92, 83))

    def test_possible_stronger_result_reaches_the_reader_separately_from_best(self):
        source = dict(model="Older", source="paper", url="study", quote="All questions",
                      score=45, scale=100, **judgment({"id": "A", "model": "Older"}))
        other = dict(source, model="Newer", score=96, scope="unknown", reason="No split given")
        self.st["profiles"]["demo"]["best_reported"] = source
        self.st["profiles"]["demo"]["other_results"] = [other]
        priority.prepare_scores(self.st, {}, TODAY)
        reader = Reader("verify", verify.SYSTEM, state=self.state, waits=[])
        with patch.object(api, "complete", return_value=json.dumps(self.answer)):
            review = verify.assess(self.bench, self.st, reader)
        request = json.loads(self.events("verify")[0]["request"])
        self.assertEqual(request["best"]["model"], "Older")
        self.assertEqual(request["unconfirmed"]["url"], "study")
        self.assertNotIn("pct", request["unconfirmed"])
        self.assertEqual(self.st["score_questions"]["demo"]["detail"], "No split given")
        self.st["reviews"] = {"demo": review}
        self.assertIs(verify.current(self.st, self.bench), review)
        other["scope"] = "subset"
        priority.prepare_scores(self.st, {}, TODAY)
        self.assertNotIn("unconfirmed", verify.target_for(self.bench, self.st))
        self.assertIsNone(verify.current(self.st, self.bench))

    def test_reader_uses_the_selected_protocol_and_keeps_the_archive(self):
        docs = records.sources(self.state, self.packet["input"])
        docs["s2"] = dict(kind="page", url="variant", text="This adaptation gives the answer.")
        profile = self.st["profiles"]["demo"]
        profile["other_sources"] = ["s2"]
        reader = Reader("verify", verify.SYSTEM, state=self.state, waits=[])
        with patch.object(records, "sources", return_value=docs), patch.object(
                api, "complete", return_value=json.dumps(self.answer)):
            self.assertTrue(verify.assess(self.bench, self.st, reader))
        request = json.loads(self.events("verify")[0]["request"])
        self.assertEqual(list(request["sources"]), ["s1"])
        self.assertIn("s2", docs)
        target = scores.comparison(self.bench, profile)
        batch = target, {"work": {"documents": profile["input"]}}
        with patch.object(records, "sources", return_value=docs), patch.object(
                api, "complete", return_value='{"results":[]}'):
            scores.review(batch, Reader("scores", scores.SYSTEM, state=self.state, waits=[]))
        score_request = json.loads(self.events("scores")[0]["request"])
        self.assertEqual(list(score_request["sources"]), ["s1"])

    def test_catch_up_resumes_the_original_and_logs_failed_validation(self):
        reader = Reader("verify", verify.SYSTEM, state=self.state, backfill=True, waits=[])
        replies = ["{}", json.dumps(self.answer)]
        with patch.object(api, "complete", side_effect=replies):
            results = [verify.assess(b, self.st, reader) for batch in reader.passes([self.bench]) for b in batch]
        self.assertIsNone(results[0])
        self.assertEqual(results[1]["stars"], 4)
        failed, recovered = self.events("verify")
        self.assertIn("stars", failed["error"])
        self.assertEqual(failed["request_id"], recovered["request_id"])
        self.assertEqual(recovered["attempt"], 2)

    def test_missing_documents_leave_room_for_the_next_review(self):
        self.st["profiles"]["missing"] = dict(self.st["profiles"]["demo"], input="lost")
        with patch.object(queue, "source_index", return_value={}):
            selected, missing = queue.select_reads(self.state, self.st, ["missing", "demo", "other"], 1,
                                                    lambda i: (i, self.st["profiles"][i]["input"]))
        self.assertEqual((selected, missing), (["demo"], 1))

    def test_daily_waits_for_missing_documents_but_backfill_stops(self):
        self.st["profiles"]["demo"]["input"] = "lost"
        job = ({"id": "demo"}, {"key": {"documents": "lost"}})
        args = ["--state-dir", str(self.state), "--apply"]
        with (patch.object(priority, "load", return_value=self.st),
              patch.object(queue, "source_index", return_value={}),
              patch.object(scores, "pending_batches", return_value=[job]),
              patch.object(api, "complete") as model, patch.object(api, "model_name", return_value="test"),
              patch.object(common, "say") as report):
            self.assertEqual(scores.main(args), 0)
            counts = json.loads(report.call_args.args[0].removeprefix("RESULT "))
            self.assertEqual((counts["missing_sources"], counts["attempted"], counts["remaining"]), (1, 0, 1))
            self.assertEqual(scores.main([*args, "--backfill"]), 1)
            model.assert_not_called()

    def test_missing_originals_cannot_be_replaced_by_a_newer_packet(self):
        self.st["profiles"]["demo"]["input"] = "older"
        reader = Reader("verify", verify.SYSTEM, state=self.state, waits=[])
        with patch.object(packets, "build", return_value=self.packet), patch.object(api, "complete") as model:
            self.assertIsNone(verify.assess(self.bench, self.st, reader))
            model.assert_not_called()
        self.assertIn("unavailable", self.events("verify-checks")[0]["error"])

    def test_citations_are_bound_to_the_requested_document_and_keep_repeated_roles(self):
        sources = records.passages({"s1": dict(kind="paper", url="first", text=PAPER),
                                     "s2": dict(kind="page", url="second", text=self.finding)})
        with self.assertRaisesRegex(ValueError, "unknown passage"):
            verify.validate(self.answer, {}, sources)
        self.answer["evidence"]["results"] = ["s2.1"]
        self.answer["evidence"]["design"].append("s1.3")
        review = verify.validate(self.answer, {}, sources)
        self.assertEqual(review["evidence"]["results"]["urls"], ["second"])
        self.assertIn("real close files", review["evidence"]["design"]["quote"])


class Identity(unittest.TestCase):
    def test_names_preserve_numeric_boundaries_and_ambiguous_titles(self):
        self.assertNotEqual(resolve._new_rules("Work 2.1"), resolve._new_rules("Work 21"))
        self.assertEqual(resolve._new_rules("Work v2.0"), resolve._new_rules("Work 2"))
        self.assertNotEqual(resolve._new_rules("X*Bench"), resolve._new_rules("XBench"))
        names = [dict(id="a", name="Work", aliases=["Work 2.1"]),
                 dict(id="b", name="Work 2.1", parent="a"), dict(id="c", name="Work 21")]
        self.assertEqual(priority.name_index(names)["work2dot1"], "b")
        self.assertNotIn("work21", priority.name_index(names + [dict(id="d", name="Work 21")]))

    def test_separation_requires_an_attributed_reason_for_this_pair(self):
        root = dict(id="a", name="Work")
        child = dict(id="b", name="Work 2", parent="a", relation="version")
        profile = dict(relationship="unrelated", identity_note="Different authors and work.",
                       proposed_parent="Other", evidence={"identity": ["source"]})
        common.apply_relationships([root, child], {"b": profile})
        self.assertEqual(child["parent"], "a")
        profile["proposed_parent"] = "a"
        root["name"] = "Revised title"
        common.apply_relationships([root, child], {"b": profile})
        self.assertIsNone(child["parent"])
        self.assertEqual(resolve.Resolver.public(child)["proposed_parent"], "a")

    def test_a_tag_is_a_lead_for_only_the_requested_release(self):
        bench = dict(name="Work 2.1", repo="org/work", relation="version")
        with tempfile.TemporaryDirectory() as tmp:
            cache = packets.Cache(Path(tmp), offline=True)
            tags = ["v2.10", "v2.1.1", "v2.1.0", "v2.1", "v12.1"]
            cache.put(packets.release_feed(bench), dict(ok=True, releases=[dict(tag=v) for v in tags]))
            self.assertEqual([r["tag"] for r in packets.release_notes(bench, cache, 7, [])], ["v2.1.0", "v2.1"])

    def test_newly_identified_version_is_reviewed_within_the_same_budget(self):
        st = fixture()
        st["by_id"]["mini"].update(name="Demo 1.1", relation="version")
        st["profiles"]["mini"] = dict(st["profiles"]["demo"], edition={"name": "Demo 1.1"})
        st["model_cards"]["benchmarks"] = []
        st["release_reports"] = []
        st["leaderboards"]["benchmarks"] = [dict(name="Demo", source="LLM Stats",
            url="https://example.org", scores=[dict(model="A", score=90, quote="A scored 90% on v1.1")])]
        calls = []

        def respond(system, request, **kwargs):
            data = json.loads(request)
            bid = data["target"]["id"]
            calls.append(bid)
            scope = "overall" if bid == "mini" else "variant"
            return json.dumps([dict(judgment(r), scope=scope, version="v1.1", edition_id="mini") for r in data["rows"]])

        with tempfile.TemporaryDirectory() as tmp, patch.object(priority, "load", return_value=st), \
                patch.object(common, "today", return_value=TODAY), patch.object(scores.api, "complete", respond), \
                patch.object(scores.api, "model_name", return_value="test"):
            args = ["--apply", "--state-dir", tmp]
            self.assertEqual(scores.main(args + ["--all"]), 0)
            self.assertEqual(calls, ["demo", "mini"])
            self.assertEqual(scores.main(args + ["--all"]), 0)
            self.assertEqual(len(calls), 2)
            st["score_reviews"].clear()
            self.assertEqual(scores.main(args + ["--limit", "1"]), 0)
            self.assertEqual(calls, ["demo", "mini", "demo"])
            self.assertEqual(scores.main(args + ["--limit", "1"]), 0)
            self.assertEqual(calls[-1], "mini")
