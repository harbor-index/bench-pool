import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import backfill, common, export, priority, site_check
from bp.judge import api, packets, queue, release, runner, scores
from tests.test_external_scores import judgment
from tests.test_judge import PAPER, good_profile


class Backfill(unittest.TestCase):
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
        self.profiles = [dict(id=i, include="yes", read=dict(paper=True),
                              judged_by=dict(prompt="profile-3")) for i in ("a", "b")]
        common.write_jsonl(data / "state/profiles.jsonl", self.profiles)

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
            self.profiles[0]["judged_by"]["prompt"] = "profile-4"
            common.write_jsonl(self.state / "profiles.jsonl", self.profiles)
            self.assertEqual(backfill.selection(self.work, None, reviewed=True), ["a"])
            self.assertEqual(common.read_jsonl(common.DATA / "state/profiles.jsonl")[0]["judged_by"]["prompt"], "profile-3")
            with self.assertRaises(SystemExit):
                backfill.main(["prepare", "--apply"])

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
        backfill.require_complete(self.work)

    def test_report_selection_respects_model_even_on_a_shared_url(self):
        backfill.main(["prepare", "--apply"])
        cards = [dict(name=i.upper(), cards=[dict(url="shared", model=i)]) for i in ("a", "b")]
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

        def respond(system, request, **kwargs):
            if system == release.SYSTEM:
                result = dict(status="reported", radar_id="a", model="Delta", label=bench["name"],
                              value="84%", evidence=["block-1"], reason="Named in the text.")
                return json.dumps({"results": [result]})
            if system == scores.SYSTEM:
                return json.dumps({"results": [judgment(row) for row in json.loads(request)["rows"]]})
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
            self.assertEqual(send.call_count, 3)
        backfill.require_complete(self.work)
        out = self.work / "site"
        self.assertEqual(priority.main(local), 0)
        self.assertEqual(export.main([*local, "--out-dir", str(out)]), 0)
        self.assertEqual(site_check.validate(out, self.state)["readings"], 1)
        candidate, = common.read_json(out / "candidates.json")
        self.assertEqual(candidate["score_pct"], 84)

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
