import gzip
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import backfill, common, export, health, priority, site_check
from bp.judge import api, packets, queue, records, release, runner, scores, verify
from tests.test_external_scores import judgment
from tests.test_judge import PAPER, good_profile


class Backfill(unittest.TestCase):
    def test_large_state_round_trip_and_replacement(self):
        path = self.state / "profiles.jsonl"
        rows = [dict(id=str(n), name="解析") for n in range(6)]
        with patch.object(common, "STATE_PART_BYTES", 56):
            common.write_jsonl(path, rows[::-1])
            self.assertTrue(any(path.parent.glob("profiles.jsonl.part-*")))
            self.assertEqual(common.read_jsonl(path), rows)
            self.assertEqual(health.count_state(self.state)["profiles"], len(rows))
            common.write_jsonl(path, rows[:1])
            self.assertEqual(common.read_jsonl(path), rows[:1])
            self.assertFalse(any(path.parent.glob("profiles.jsonl.part-*")))

    def test_interrupted_replacement_never_combines_generations(self):
        path = self.state / "profiles.jsonl"
        old = [{"id": c} for c in "bcdefg"]
        new = [{"id": c} for c in "abcdefg"]
        replace = Path.replace

        def interrupt(part, target):
            if part.name.endswith("part-0001"):
                raise InterruptedError
            return replace(part, target)

        with patch.object(common, "STATE_PART_BYTES", 22):
            common.write_jsonl(path, old)
            with patch.object(common, "write_json", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                common.write_jsonl(path, new)
            self.assertEqual(common.read_jsonl(path), old)
            with patch.object(Path, "replace", interrupt), self.assertRaises(InterruptedError):
                common.write_jsonl(path, new)
            # The report refresh saves only the <name>.jsonl* paths.
            restored = self.work / "restored"
            restored.mkdir()
            for item in path.parent.glob(path.name + "*"):
                (shutil.copytree if item.is_dir() else shutil.copy)(item, restored / item.name)
            self.assertEqual(common.read_jsonl(restored / path.name), new)
            self.assertEqual(common.read_jsonl(path), new)
            self.assertEqual(health.count_state(self.state)["profiles"], len(new))
            common.write_jsonl(path, old[:1])
            self.assertEqual(common.read_jsonl(path), old[:1])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)
        self.work = data / "work/backfill"
        self.state = self.work / "state"
        self.ids = data / "ids.txt"
        self.ids.write_text("a\n")
        for name, folder in (("DATA", data), ("WORK", data / "work")):
            override = patch.object(common, name, folder)
            override.start()
            self.addCleanup(override.stop)
        benches = [dict(id=i, name=i.upper(), parent=None) for i in ("a", "b")]
        common.write_json(data / "ids.json", dict(merged={}, by_key={}, by_record={}, next=3))
        common.write_json(data / "state/adapter.json", {"rows": []})
        common.write_jsonl(data / "state/benchmarks.jsonl", benches)
        self.profiles = [dict(id=i, include="yes", input=i, read=dict(paper=True),
                              judged_by=dict(prompt="profile-3")) for i in ("a", "b")]
        common.write_jsonl(data / "state/profiles.jsonl", self.profiles)

    def test_resume_respects_ids_published_by_daily(self):
        common.write_json(common.DATA / "adapter-links.json", {"obsolete": "link"})
        backfill.main(["prepare", "--all", "--apply"])
        (common.DATA / "adapter-links.json").unlink()
        common.write_json(common.DATA / "task-scopes.json", {"new": "scope"})
        live = dict(next=4, by_key={"first": "a", "new": "b"}, by_record={"p": "a", "q": "b"}, merged={})
        staged = dict(next=5, by_key={"first": "a", "other": "b", "third": "c"},
                      by_record={"p": "a", "r": "b", "s": "c"}, merged={})
        common.write_json(common.DATA / "ids.json", live)
        common.write_json(self.work / "ids.json", staged)
        common.write_jsonl(common.DATA / "state/signals.jsonl", [{"id": "b"}])
        common.write_jsonl(common.DATA / "state/screen.jsonl", [{"id": "q"}])
        common.write_jsonl(self.state / "screen.jsonl", [{"id": "r"}])
        common.write_jsonl(self.state / "profiles.jsonl", [{"id": i} for i in "abc"])
        common.write_jsonl(self.state / "score_reviews.jsonl", [{"id": "hash", "benchmark": "b"}])
        paper = dict(kind="paper", url="https://example.org/paper")
        code = dict(kind="code", url="https://example.org/new")
        common.write_jsonl(common.DATA / "state/found_links.jsonl", [
            dict(id="a", checked="2026-12-29", links=[code]), dict(id="b", links=[paper])])
        common.write_jsonl(self.state / "found_links.jsonl", [
            dict(id="a", checked="2026-12-28", links=[dict(code, url="old"), paper]),
            dict(id="b", links=[code])])
        (self.work / "catalogue.ready").touch()
        backfill.main(["sync", "--apply"])
        self.assertFalse((self.work / "adapter-links.json").exists())
        self.assertEqual(common.read_json(self.work / "task-scopes.json"), {"new": "scope"})
        found = common.by_id(common.read_jsonl(self.state / "found_links.jsonl"))
        self.assertEqual(found["a"]["links"], [code, paper])
        self.assertEqual(found["b"]["links"], [paper])
        ids = common.read_json(self.work / "ids.json")
        self.assertEqual(ids["by_record"], {"p": "a", "q": "b", "s": "c"})
        self.assertEqual(ids["next"], 5)
        self.assertEqual(common.read_jsonl(self.state / "profiles.jsonl"), [{"id": "a"}, {"id": "c"}])
        self.assertEqual(common.read_jsonl(self.state / "screen.jsonl"), [{"id": "q"}, {"id": "r"}])
        self.assertFalse(common.read_jsonl(self.state / "score_reviews.jsonl"))
        self.assertFalse((self.work / "catalogue.ready").exists())
        self.assertEqual(common.read_json(common.DATA / "ids.json"), live)

    def test_resume_merges_paper_and_catalogue_lookups_by_their_own_dates(self):
        dataset = {"kind": "data", "url": "updated", "from": "arxiv paper links"}
        repo = {"kind": "code", "url": "current"}
        published = dict(checked="2026-12-29", paper_checked="2026-12-27",
                         links=[repo, dict(dataset, url="old")])
        staged = dict(checked="2026-12-28", paper_checked="2026-12-30",
                      links=[dict(repo, url="old"), dataset])
        merged = backfill.merge_links(published, staged)
        self.assertEqual(merged["links"], [repo, dataset])
        self.assertEqual(merged["checked"], published["checked"])
        self.assertEqual(merged["paper_checked"], staged["paper_checked"])

    def test_preview_creates_nothing_and_selection_is_isolated(self):
        with patch("bp.backfill.subprocess.call", return_value=0) as invoke:
            backfill.main(["prepare"])
            self.assertFalse(self.work.exists())
            backfill.main(["prepare", "--apply"])
            args = ["profile", "--ids-file", str(self.ids)]
            backfill.main(args)
            invoke.assert_not_called()
            backfill.main([*args, "--apply"])
            command = invoke.call_args.args[0]
            self.assertIn(str(self.state), command)
            self.assertIn("--backfill", command)
            self.assertNotIn("--finalize-backfill", command)
            self.assertEqual((self.work / "profile.txt").read_text(), "a\n")
            self.assertNotIn(str(common.DATA / "state"), command)
            self.assertIn(str(self.work), invoke.call_args.kwargs["env"]["BP_USAGE_FILE"])
            self.assertEqual(backfill.selection(self.work, self.ids, reviewed=True), [])
            with self.assertRaisesRegex(SystemExit, "profiles pending"):
                backfill.main(["profile", "--all", "--apply"])
            self.assertIn("--finalize-backfill", invoke.call_args.args[0])
            self.profiles[0]["judged_by"]["prompt"] = queue.PROFILE_VERSION
            common.write_jsonl(self.state / "profiles.jsonl", self.profiles)
            self.assertEqual(backfill.selection(self.work, None, reviewed=True), ["a"])
            self.assertEqual(common.read_jsonl(common.DATA / "state/profiles.jsonl")[0]["judged_by"]["prompt"], "profile-3")
            with self.assertRaises(SystemExit):
                backfill.main(["prepare", "--apply"])

    def test_fresh_review_preserves_catalogue_and_drops_previous_decisions_only_in_work(self):
        names = ("profiles", "score_sources", "score_reviews", "verification", "series", "release_readings")
        for name in names[1:]:
            common.write_jsonl(common.DATA / "state" / (name + ".jsonl"), [dict(id="a")])
        backfill.main(["prepare", "--all", "--apply"])
        self.assertEqual(set(backfill.selection(self.work, None)), {"a", "b"})
        for name in names:
            self.assertEqual(common.read_jsonl(self.state / (name + ".jsonl")), [])
            self.assertTrue(common.read_jsonl(common.DATA / "state" / (name + ".jsonl")))

    def test_saved_edition_can_finish_after_its_source_leaves_the_catalogue(self):
        for profile in self.profiles:
            profile["judged_by"]["prompt"] = queue.PROFILE_VERSION
        data = common.DATA
        main, child = common.read_jsonl(data / "state/benchmarks.jsonl")
        child.update(parent="a", relation="version")
        common.write_jsonl(data / "state/benchmarks.jsonl", [main, child])
        self.profiles[1]["edition"] = {"name": child["name"]}
        common.write_jsonl(data / "state/profiles.jsonl", self.profiles)
        sources = data / "raw/reviews/sources"
        sources.mkdir(parents=True)
        (sources / "b.json.gz").write_bytes(gzip.compress(b'{"paper": "archived"}'))
        backfill.main(["prepare", "--apply"])
        self.assertEqual(records.sources(self.state, "b"), {"paper": "archived"})
        with patch.object(queue, "source_index", return_value={"a": main}):
            self.assertEqual(backfill.selection(self.work, None), [])
            self.assertEqual(backfill.selection(self.work, None, reviewed=True), ["a", "b"])

    def test_new_edition_sources_are_read_before_the_final_review(self):
        backfill.main(["prepare", "--apply"])
        common.write_json(common.DATA / "task-scopes.json", {"a": {"name": "A"}})
        with patch.object(backfill, "selection", side_effect=[["b"], []]), \
                patch.object(backfill, "run_stage", return_value=0) as run:
            self.assertEqual(backfill.main(["review", "--all", "--apply"]), 0)
            self.assertEqual(common.read_json(self.work / "task-scopes.json"), {"a": {"name": "A"}})
            self.assertEqual([c.args[0] for c in run.call_args_list],
                             ["profile", "scores", "profile", "scores", "verify"])

    def test_full_export_waits_for_profiles_reports_and_scores(self):
        backfill.main(["prepare", "--apply"])
        version, _ = queue.prompt("profile")
        self.profiles[0]["judged_by"]["prompt"] = version
        path = self.state / "profiles.jsonl"
        common.write_jsonl(path, self.profiles)
        with self.assertRaisesRegex(SystemExit, "profiles pending: b"):
            backfill.main(["export", "--all", "--apply"])
        self.assertFalse((self.work / "site").exists())
        self.assertEqual(backfill.selection(self.work, None), ["b"])
        self.profiles[1]["judged_by"]["prompt"] = version
        common.write_jsonl(path, self.profiles)

        card = dict(url="https://example.org/report", model="Example", published="2024-01-01")
        entry = dict(name="A", radar_id="a", cards=[card], scores=[dict(model="Example", url=card["url"], score=60)])
        report = dict(id="r", card=card, sha256="digest", cells=[])
        common.write_json(self.state / "model_cards.json", dict(benchmarks=[entry]))
        common.write_jsonl(self.state / "release_reports.jsonl", [report])
        reading = dict(report, prompt=release.VERSION, results=[])
        for rows in ([], [dict(reading, status="failed")], [dict(reading, sha256="old")]):
            common.write_jsonl(self.state / "release_readings.jsonl", rows)
            with self.assertRaisesRegex(SystemExit, "Release report pending"):
                backfill.require_complete(self.work)
        common.write_jsonl(self.state / "release_readings.jsonl", [dict(reading, status="no_material")])
        with self.assertRaisesRegex(SystemExit, "score reviews pending"):
            backfill.require_complete(self.work)
        st = priority.load(self.state)
        (_, rows), = scores.groups(st, priority.mentions(st))
        common.write_jsonl(self.state / "score_reviews.jsonl", [dict(id=k, fields={}) for k in rows])
        with self.assertRaisesRegex(SystemExit, "research assessments pending"):
            backfill.require_complete(self.work)
        common.write_jsonl(self.state / "verification.jsonl", [
            dict(id=b["id"], fingerprint=verify.fingerprint(verify.material(b, st["profiles"][b["id"]])))
            for b in st["benchmarks"]])
        with self.assertRaisesRegex(SystemExit, "evidence searches pending"):
            backfill.require_complete(self.work)
        common.write_jsonl(self.state / "score_sources.jsonl", [dict(id=i, documents=[]) for i in ("a", "b")])
        backfill.require_complete(self.work)

    def test_report_selection_respects_model_even_on_a_shared_url(self):
        backfill.main(["prepare", "--apply"])
        cards = [dict(name=i.upper(), radar_id=i, cards=[dict(url="shared", model=i)]) for i in ("a", "b")]
        common.write_json(self.state / "model_cards.json", dict(benchmarks=cards))
        common.write_jsonl(self.state / "release_reports.jsonl",
                           [dict(id=i, card=dict(url="shared", model=i)) for i in ("a", "b")])
        self.assertEqual(backfill.report_ids(self.state, {"a"}), ["a"])
        self.ids.write_text("")
        with self.assertRaises(SystemExit):
            backfill.selection(self.work, self.ids)

    def test_offline_review_through_site_export(self):
        bench = dict(id="a", name="ExampleBench", arxiv="2611.00001")
        common.write_jsonl(self.state / "benchmarks.jsonl", [bench])
        common.write_jsonl(self.state / "profiles.jsonl", self.profiles[:1])
        cache = packets.Cache(self.work / "pages", offline=True)
        cache.put("https://arxiv.org/html/2611.00001", dict(ok=True, text=PAPER, via="arxiv html"))
        card = dict(model="Delta", url="https://example.org/report", published="2024-01-01")
        entry = dict(name=bench["name"], radar_id="a", cards=[card])
        raw = b"<p>Delta solved 84% of ExampleBench with Agent A using default tools.</p>"
        report = dict(id="r", card=card, status="html", cells=[], sha256=hashlib.sha256(raw).hexdigest())
        common.write_json(self.state / "model_cards.json", dict(benchmarks=[entry]))
        common.write_jsonl(self.state / "release_reports.jsonl", [report])
        common.write_jsonl(self.state / "score_sources.jsonl", [dict(id="a", documents=[])])

        def respond(system, request, **kwargs):
            if system == release.SYSTEM:
                result = dict(status="reported", radar_id="a", model="Delta", label=bench["name"],
                              value_id="n1", evidence=["block-1"], reason="Named in the text.")
                return json.dumps({"results": [result]})
            if system in (scores.SYSTEM, scores.DOCUMENT_SYSTEM):
                data = json.loads(request)
                if "sources" in data:
                    decision = judgment({"id": "A", "model": "Example Model 4"})
                    decision.update(model="Example Model 4", value_id="n6", refs=["s1.6"])
                    return json.dumps({"results": [decision]})
                return json.dumps({"results": [judgment(row) for row in data["rows"]]})
            if system == verify.SYSTEM:
                self.assertEqual(json.loads(request)["best"]["pct"], 84)
                docs = json.loads(request)["sources"]
                self.assertIn("120 accounting tasks", docs["s1"]["passages"]["s1.2"])
                return json.dumps(dict(stars=3, saturation="Most tasks pass under the standard setup.",
                                       evidence={"design": ["s1.2"], "verifier": ["s1.3"]},
                                       note="Checks the workbook state."))
            return json.dumps(good_profile("a"))

        local = ["--state-dir", str(self.state)]
        with (
            patch.object(api, "complete", side_effect=respond) as send,
            patch.object(api, "model_name", return_value="mock"),
            patch.object(release.reports, "read", return_value=raw),
        ):
            _, code = runner.run_profile(self.state, cache, None, ["a"], False, backfill=True)
            self.assertEqual(code, 0)
            self.assertEqual(release.main([*local, "--offline", "--apply", "--backfill"]), 0)
            with self.assertRaisesRegex(SystemExit, "score reviews pending"):
                backfill.require_complete(self.work)
            self.assertEqual(scores.main([*local, "--all", "--apply", "--backfill"]), 0)
            with self.assertRaisesRegex(SystemExit, "research assessments pending"):
                backfill.require_complete(self.work)
            self.assertEqual(verify.main([*local, "--apply", "--backfill"]), 0)
            self.assertEqual(send.call_count, 5)
        backfill.require_complete(self.work)
        out = self.work / "site"
        self.assertEqual(priority.main(local), 0)
        self.assertEqual(export.main([*local, "--out-dir", str(out)]), 0)
        self.assertEqual(site_check.validate(out, self.state)["readings"], 1)
        candidate, = common.read_json(out / "candidates.json")
        self.assertEqual(candidate["score_pct"], 84)
        self.assertEqual(candidate["level"], "high")

        def events(stage):
            with gzip.open(records.directory(self.state) / f"{stage}.jsonl.gz", "rt") as stream:
                return list(map(json.loads, stream))

        for stage, check in (("profile", "profile"), ("reports", "report"), ("scores", "score"), ("verify", "verify")):
            ids = [records.request_id(call["system"], call["request"]) for call in events(stage)]
            self.assertCountEqual(ids, [row["request_id"] for row in events(check + "-checks")])
        self.assertEqual(len(events("profile")), 1)
        self.assertEqual(events("verify-checks")[0]["priority"], candidate["level"])
        self.assertEqual(events("profile")[0]["source_input"], events("verify")[0]["source_input"])
        self.assertFalse(list(out.rglob("*.gz")))
        for path in out.rglob("*.json"):
            self.assertNotIn("request_id", path.read_text())

    def test_usage_only_records_billed_counts(self):
        log = self.ids.parent / "usage.jsonl"
        api.record_usage(log, dict(usage=dict(prompt_tokens=500, completion_tokens=50,
                                              prompt_cache_hit_tokens=120,
                                              completion_tokens_details={"reasoning_tokens": 20}),
                                   choices=["private"]), "mock")
        api.record_usage(log, {}, "mock")
        first, second = common.read_jsonl(log)
        self.assertEqual([first[k] for k in ("input", "output", "cached", "reasoning")], [500, 50, 120, 20])
        self.assertNotIn("private", log.read_text())
        self.assertIsNone(second["input"])
