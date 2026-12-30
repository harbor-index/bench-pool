"""Tests for bp/judge: passage references, due rules, ingest, the api backend.

No real network: `common.fetch` is replaced by a function that fails, pages are seeded into a
scratch cache, and the api backend talks to a fake endpoint on 127.0.0.1.

    python3 -m unittest discover -s tests -p test_judge.py -v
    python3 tests/test_judge.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contextlib
import datetime as dt
import gzip
import http.server
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from bp import backfill, common, export, priority
from bp.judge import __main__ as cli
from bp.judge import api, local, packets, queue, records, schema, store

PAPER = ("ExampleBench: Benchmarking Agents on Month-End Close\n"
         "We introduce ExampleBench, a benchmark of 120 accounting tasks sourced from the month-end close of 14 firms.\n"
         "Tasks were written by practising accountants from real close files. "
         "Each task ships with a script that checks the final state of the workbook.\n"
         "We release 80 tasks at https://huggingface.co/datasets/example-org/example-bench and keep 40 as a private test set.\n"
         "Tasks are distributed in Harbor format.\n"
         "The best agent, Example Model 4, passes 32.5% of tasks.\n" + "Filler sentence about the method. " * 150)


def good_profile(bench_id="bp-000001") -> dict:
    row = {
        "id": bench_id, "include": "yes", "area": 7, "sub": "Finance & Economics",
        "highlight": "Tasks come from the month-end close of 14 firms.", "why_not": None,
        "problem": "Can an agent carry out month-end accounting work?",
        "design": "Scripts check the final state of each workbook.", "tasks_count_id": "n1",
        "evaluation": "An agent completes 120 accounting tasks.",
        "edition": None, "relationship": None, "identity_note": None,
        "release": {
            "tasks": "partial", "tasks_url": "https://huggingface.co/datasets/example-org/example-bench",
            "subsets": [{"name": "Public", "purpose": "dev_test", "size": 80, "note": "released"},
                        {"name": "Held-out", "purpose": "dev_test", "size": 40, "note": "kept private"}],
            "trajectories": "not_stated", "oracle": "not_stated",
            "verifier": ["state_check"], "verifier_note": "Scripts check the result.",
            "origin": ["real_artifacts", "expert_written"], "origin_note": "Prepared by accountants.",
            "reformed_from": []},
        "harbor_format": "authors",
        "refs": {"evaluation": ["s1.2"], "highlight": ["s1.2"], "design": ["s1.3"], "tasks": ["s1.4"],
                 "verifier": ["s1.3"], "origin": ["s1.3"], "harbor_format": ["s1.5"]},
    }
    return row


def no_network(*args, **kwargs):
    raise common.FetchError(str(args[0]) if args else "?", None, "network disabled in tests")


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bp-judge-test-"))
        self.state, self.work, self.cache_dir = self.tmp / "state", self.tmp / "work", self.tmp / "cache"
        self.state.mkdir()
        self.cache = packets.Cache(self.cache_dir)
        patcher = mock.patch.object(common, "fetch", no_network)
        patcher.start()
        self.addCleanup(patcher.stop)

    def bench(self, bid, arxiv=None, first_seen="2026-11-01", parent=None, summary="", links=None):
        return {"id": bid, "name": f"Bench {bid}", "parent": parent, "arxiv": arxiv, "links": links or [],
                "first_seen": first_seen, "summary": summary}

    def seed_paper(self, arxiv, text=PAPER):
        self.cache.put(f"https://arxiv.org/html/{arxiv}", {"ok": True, "text": text, "via": "arxiv html"})

    def write_benchmarks(self, rows):
        common.write_jsonl(self.state / "benchmarks.jsonl", rows)

    def main(self, *argv) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main([*argv, "--state-dir", str(self.state), "--work-dir", str(self.work),
                             "--cache-dir", str(self.cache_dir), "--candidates", str(self.tmp / "candidates.jsonl")])
        return code, out.getvalue()

    @staticmethod
    def result(output: str) -> dict:
        return json.loads([l for l in output.splitlines() if l.startswith("RESULT ")][-1][7:])


# ------------------------------------------------------------------ schema

def validate(row, text=PAPER):
    return schema.validate_profile(row, text, sections=[("paper", "https://example.org/paper", 0, len(text))])


class TestPassages(unittest.TestCase):
    def test_numbering_preserves_exact_rows(self):
        text = "Total: 40\nA      30 (75% )\nB      31 (77.5%)"
        docs = records.passages(records.documents(text, [("paper", "url", 0, len(text))]))
        proof = records.citation(docs, ["s1.2", "s1.1"])
        self.assertEqual(proof["urls"], ["url"])
        self.assertEqual(proof["quote"], "A      30 (75% ) … Total: 40")

    def test_url_from_another_document_is_not_substituted(self):
        row = good_profile()
        row["release"]["tasks_url"] = "https://invalid.example"
        clean, errors = validate(row)
        self.assertIsNone(clean["release"]["tasks_url"])
        self.assertTrue(errors)


class TestPacketText(unittest.TestCase):
    def test_text_keeps_explicit_selection_with_the_label(self):
        html = """<button aria-pressed='false'>Public</button>
                  <button aria-selected="true"><b>Private</b></button><button>Other</button>"""
        self.assertEqual(packets.html_to_text(html).split(),
                         "[not selected] Public [selected] Private Other".split())

    def test_long_paper_keeps_late_protocol_tables_and_appendix_in_order(self):
        filler = "Background material.\n" * 3600
        evidence = ["1 Introduction", "3 Methods\nSplit by repository.", "4 Evaluation protocol\nOne attempt.",
                    "Table 8: Full set\nModel A 65%", "Appendix B\nNo extra tools."]
        paper = filler.join(evidence) + filler
        excerpt = packets.paper_excerpt(paper, 90_000)
        self.assertLessEqual(len(excerpt), 90_000)
        self.assertTrue(excerpt.startswith(evidence[0]))
        offsets = [excerpt.index(t) for t in evidence]
        self.assertEqual(offsets, sorted(offsets))
        self.assertIn("[passage omitted]", excerpt)
        self.assertEqual(packets.paper_excerpt(PAPER, 90_000), PAPER)

    def test_pdf_appendix_kept_after_references(self):
        body = ("Intro text. " * 400 + "\nReferences\n"
                "A. Smith, B. Jones. A paper. 2024.\nC. Lee. Another, 2025.\n"
                "\nA. Benchmark Construction and Workplace Environments\nTasks are distributed in Harbor format.\n"
                "\nB. Evaluation Protocol\nMore.\n")
        out = packets.drop_references(body)
        self.assertNotIn("A. Smith", out)
        self.assertIn("Tasks are distributed in Harbor format.", out)
        single = body.split("A. Benchmark")[0] + "A. Evaluation Protocol\nOne attempt."
        self.assertIn("One attempt.", packets.drop_references(single))


class TestValidateProfile(unittest.TestCase):
    def test_good_row_passes_clean(self):
        clean, problems = validate(good_profile())
        self.assertEqual(problems, [])
        self.assertEqual(clean["release"]["tasks"], "partial")
        self.assertEqual(clean["harbor_format"]["value"], "authors")
        self.assertNotIn("best_reported", clean)
        self.assertEqual(clean["release"]["tasks_url"], "https://huggingface.co/datasets/example-org/example-bench")

    def test_invalid_refs_are_reported_without_silently_rewriting_the_answer(self):
        row = good_profile()
        row["refs"]["tasks"] = ["s1.999"]
        clean, problems = validate(row)
        self.assertIsNone(clean)
        self.assertIn("unknown passage", problems[0])
        self.assertEqual(row["release"]["tasks"], "partial")

    def test_missing_references(self):
        for key in ("verifier", "tasks", "origin", "harbor_format"):
            row = good_profile()
            del row["refs"][key]
            clean, problems = validate(row)
            self.assertIsNone(clean)
            self.assertIn(key, problems[0])

    def test_counts_derive_the_value_and_citation_from_one_selection(self):
        row, problems = validate(dict(good_profile(), tasks_count_id="n4", collection_count_id="n1"))
        self.assertFalse(problems)
        self.assertEqual(row["tasks_count"], 40)
        self.assertEqual(row["refs"]["tasks_count"], ["s1.4"])
        self.assertEqual(row["collection_count"], 120)
        self.assertEqual(row["refs"]["collection_count"], ["s1.2"])
        for value in ("n9999", "n6", 7.5, True):
            row, problems = validate(dict(good_profile(), tasks_count_id=value))
            self.assertIsNone(row["tasks_count"])
            self.assertIn("tasks_count_id", problems[0])
            self.assertEqual(row["release"]["tasks"], "partial")

    def test_profile_cannot_inject_scores(self):
        row = dict(good_profile(), best_reported={"score": 100}, other_results=[{"score": 91}])
        clean, _ = validate(row)
        self.assertNotIn("best_reported", clean)
        self.assertNotIn("other_results", clean)

    def test_rejections(self):
        row = good_profile()
        row["highlight"] = None
        self.assertIsNone(validate(row)[0])
        row = good_profile()
        row["include"] = "maybe"
        self.assertIsNone(validate(row)[0])
        row = good_profile()
        row.update(include="no", why_not=None)
        self.assertIsNone(validate(row)[0])

    def test_long_text_is_shortened(self):
        row = good_profile()
        row["highlight"] = "word " * 80
        rule = "Both conditions must hold. " * 8 + "Only the final submission counts."
        row["release"]["verifier_note"] = rule
        clean, problems = validate(row)
        self.assertLessEqual(len(clean["highlight"]), 160)
        self.assertTrue(any("shortened" in p for p in problems))
        self.assertEqual(clean["release"]["verifier_note"], rule)

    def test_no_drops_highlight(self):
        row = good_profile()
        row.update(include="no", why_not="A re-split of an older benchmark that asks no new question.")
        clean, _ = validate(row)
        self.assertIsNone(clean["highlight"])
        self.assertNotIn("highlight", clean["quotes"])


class TestValidateScreen(unittest.TestCase):
    def test_shapes(self):
        clean, problems = schema.validate_screen(schema.EXAMPLES["screen"][0], {"rid": "r-0000000000"})
        self.assertEqual((clean["bench"], clean["area"], clean["sub"], problems), (True, 1, "Repo issue/test", []))
        clean, _ = schema.validate_screen({"id": "r-1", "bench": False, "why": "A method paper."}, {"rid": "r-1"})
        self.assertEqual(clean, {"id": "r-1", "bench": False, "why": "A method paper."})
        self.assertIsNone(schema.validate_screen({"id": "r-1", "bench": True, "mode": "agentic", "area": 12, "name": "X"}, {"rid": "r-1"})[0])
        self.assertIsNone(schema.validate_screen({"id": "r-1", "bench": True, "mode": "semi", "area": 2, "name": "X"}, {"rid": "r-1"})[0])
        clean, problems = schema.validate_screen({"id": "r-1", "bench": True, "mode": "non", "area": 2, "sub": "Repo issue/test", "name": "X"}, {"rid": "r-1"})
        self.assertIsNone(clean["sub"])
        self.assertTrue(problems)

    def test_adapter_list_is_always_a_benchmark(self):
        clean, problems = schema.validate_screen({"id": "r-2", "bench": False, "why": "unsure", "mode": "agentic", "area": 5, "name": "Y"},
                                                 {"rid": "r-2", "origin": "adapter_list"})
        self.assertTrue(clean["bench"])
        self.assertTrue(problems)


# ------------------------------------------------------------------ queue

class TestDue(Scratch):
    def test_backfill_skips_incomplete_sources_and_retries_the_original_profile(self):
        bench = self.bench("bp-000001", "2611.00001")
        self.write_benchmarks([bench])
        old = dict(id=bench["id"], include="yes", read={"paper": True}, judged_by={"prompt": "profile-3"})
        common.write_jsonl(self.state / "profiles.jsonl", [old])
        self.cache.put("https://arxiv.org/abs/2611.00001", {"ok": True, "text": PAPER, "via": "arxiv abstract"})
        with mock.patch.object(api, "model_name", return_value="fake"), mock.patch.object(api, "complete") as ask:
            _, output = self.main("run", "--task", "profile", "--backfill")
        ask.assert_not_called()
        self.assertEqual(self.result(output)["unreadable"], 1)
        row, = common.read_jsonl(self.state / "profiles.jsonl")
        self.assertEqual(row["judged_by"], old["judged_by"])
        self.assertIn("paper", row["last_attempt"]["note"])
        self.assertEqual(queue.profile_due(self.state, self.cache, "profile-4", backfill=True), [(bench, "backfill")])

    def test_local_profile_keeps_sources_but_allows_a_supported_no(self):
        page = "https://example.org"
        prior = dict(id="bp-1", include="yes", read={"readme": True, "pages": [page]})
        common.write_jsonl(self.state / "profiles.jsonl", [prior])
        for read in ({"paper": True}, {"readme": True, "missing": [page]}):
            stats = store.merge("profile", self.state, [dict(prior, read=read, include="no")])
            self.assertEqual(stats["kept_old"], 1)
        revised = dict(prior, include="no", why_not="The project was withdrawn.")
        self.assertEqual(store.merge("profile", self.state, [revised])["written"], 1)
        self.assertEqual(common.read_jsonl(self.state / "profiles.jsonl"), [revised])

    def test_daily_and_backfill_include_new_and_superseded_candidates(self):
        self.seed_paper("2611.00001")
        benches = [self.bench(f"bp-{n}", "2611.00001") for n in range(5)]
        self.write_benchmarks(benches)
        rows = []
        for b in benches[:4]:
            packet = packets.build(b, self.cache)
            rows.append(dict(id=b["id"], include="yes", judged_by={"prompt": "profile-3"},
                             input=packet["input"], read=packet["read"]))
        rows[2]["include"] = "no"
        rows[3]["judged_by"]["prompt"] = "profile-4"
        common.write_jsonl(self.state / "profiles.jsonl", rows)
        def due(**kwargs):
            return [b["id"] for b, _ in queue.profile_due(self.state, self.cache, "profile-4", **kwargs)]
        self.assertEqual(due(), ["bp-0", "bp-1", "bp-4"])
        self.assertEqual(due(backfill=True), ["bp-0", "bp-1", "bp-2", "bp-4"])
        self.assertEqual(due(backfill=True, ids=["bp-1", "bp-3", "bp-4"]), ["bp-1", "bp-4"])
        self.seed_paper("2611.00001", PAPER + " Changed.")
        self.assertIn("bp-0", due())


    def test_frontier_card_before_newer_arrival(self):
        older = self.bench("bp-000001")
        newer = self.bench("bp-000002", first_seen="2026-11-02")
        self.write_benchmarks([older, newer])
        common.write_json(self.state / "model_cards.json", {"benchmarks": [
            {"name": older["name"], "cards": [{"model": "Test", "vendor": "OpenAI", "published": "2026-11-01"}]}]})
        due = queue.profile_due(self.state, self.cache, "v", today=dt.date(2026, 12, 1))
        self.assertEqual(due[0][0]["id"], older["id"])

    def test_recovered_source_triggers_immediate_retry(self):
        bench = self.bench("bp-000001", "2611.00001")
        row = dict(include="unreadable", source_urls=[], judged_at="2026-12-01", judged_by={"prompt": "v"})
        today = dt.date(2026, 12, 2)
        self.assertEqual(queue.profile_reason(bench, row, "v", self.cache, today), "source")
        row["source_urls"] = packets.source_urls(bench)
        self.assertIsNone(queue.profile_reason(bench, row, "v", self.cache, today))

    def test_profile_due_rules(self):
        version, _ = queue.prompt("profile")
        self.seed_paper("2611.00001")
        self.seed_paper("2611.00002")
        benches = [self.bench("bp-000001", "2611.00001", "2026-11-01"),        # good profile, same input: not due
                   self.bench("bp-000002", "2611.00002", "2026-11-02"),        # input changes below: due
                   self.bench("bp-000003", None, "2026-11-03"),                # no profile: new
                   self.bench("bp-000004", None, "2026-11-04"),                # no material to re-read
                   self.bench("bp-000005", None, "2026-11-05"),                # unreadable, 10 days old: retry
                   self.bench("bp-000006", None, "2026-11-06"),                # unreadable, 2 days old: not due
                   self.bench("bp-000007", None, "2026-11-07", parent="bp-000001")]   # a child: never listed
        self.write_benchmarks(benches)
        today = dt.date(2026, 12, 5)
        p1, p2 = packets.build(benches[0], self.cache), packets.build(benches[1], self.cache)
        rows = [{"id": "bp-000001", "include": "yes", "input": p1["input"], "read": p1["read"], "judged_at": "2026-12-01",
                 "judged_by": {"backend": "local", "model": "m", "prompt": version}},
                {"id": "bp-000002", "include": "no", "input": p2["input"], "read": p2["read"], "judged_at": "2026-12-01",
                 "judged_by": {"backend": "local", "model": "m", "prompt": version}},
                {"id": "bp-000004", "include": "yes", "input": "x", "read": {}, "judged_at": "2026-12-01",
                 "judged_by": {"backend": "api", "model": "m", "prompt": "profile-0"}},
                {"id": "bp-000005", "include": "unreadable", "judged_at": "2026-11-25", "judged_by": {"prompt": version}},
                {"id": "bp-000006", "include": "unreadable", "judged_at": "2026-12-03", "judged_by": {"prompt": version}}]
        common.write_jsonl(self.state / "profiles.jsonl", rows)
        self.seed_paper("2611.00002", PAPER + " A new appendix appeared.")
        due = queue.profile_due(self.state, self.cache, version, today=today)
        self.assertEqual([(b["id"], r) for b, r in due],
                         [("bp-000005", "retry"), ("bp-000003", "new"), ("bp-000002", "input")])
        due = queue.profile_due(self.state, self.cache, version, ids=["bp-000003", "bp-000001"], force=True, today=today)
        self.assertEqual([b["id"] for b, _ in due][:2], ["bp-000003", "bp-000001"])
        self.assertEqual(dict((b["id"], r) for b, r in due)["bp-000001"], "asked")

    def test_summary_only_profile_is_due_when_source_becomes_available(self):
        bench = self.bench("bp-000001", summary="Description. " * 30, links=[{"url": "https://github.com/o/r", "kind": "code"}])
        self.write_benchmarks([bench])
        packet = packets.build(bench, packets.Cache(self.cache_dir, offline=True))
        version, _ = queue.prompt("profile")
        common.write_jsonl(self.state / "profiles.jsonl", [{
            "id": bench["id"], "include": "yes", "input": packet["input"], "judged_at": common.today().isoformat(),
            "read": packet["read"], "judged_by": {"prompt": version},
        }])
        self.assertEqual(queue.profile_due(self.state, self.cache, version), [])
        with mock.patch.object(packets, "_repo", return_value={"text": PAPER, "files": ["README.md"]}):
            queue.refresh(self.state, self.cache)
        self.assertEqual(queue.profile_due(self.state, self.cache, version), [(bench, "input")])

    def test_screen_due(self):
        common.write_jsonl(self.tmp / "candidates.jsonl",
                           [{"rid": "r-a", "first_seen": "2026-11-01"}, {"rid": "r-b", "first_seen": "2026-11-03"},
                            {"rid": "r-c", "first_seen": "2026-11-02"}], key="rid")
        common.write_jsonl(self.state / "screen.jsonl", [{"id": "r-c", "bench": False}])
        self.assertEqual([c["rid"] for c in queue.screen_due(self.tmp / "candidates.jsonl", self.state)], ["r-b", "r-a"])
        self.assertEqual([c["rid"] for c in queue.screen_due(self.tmp / "candidates.jsonl", self.state, ["r-a"])], ["r-a", "r-b"])


# ------------------------------------------------------------------ local backend

class TestLocal(Scratch):
    def test_export_ingest_and_keep_good(self):
        self.seed_paper("2611.00001")
        self.seed_paper("2611.00002")
        self.write_benchmarks([self.bench("bp-000001", "2611.00001"), self.bench("bp-000002", "2611.00002"),
                               self.bench("bp-000003", None)])            # nothing to read
        old_good = {"id": "bp-000002", "include": "yes", "highlight": "old answer", "judged_at": "2026-11-01",
                    "judged_by": {"backend": "api", "model": "m", "prompt": "profile-0"}}
        common.write_jsonl(self.state / "profiles.jsonl", [old_good])
        code, out = self.main("export", "--task", "profile", "--batch", "8")
        self.assertEqual(code, 0)
        res = self.result(out)
        self.assertEqual((res["exported"], res["unreadable"]), (2, 1))
        batch_path = self.work / "profile" / "batch-001.json"
        batch = common.read_json(batch_path)
        self.assertEqual(batch["prompt_version"], queue.prompt("profile")[0])
        self.assertEqual(batch["instructions"], queue.prompt("profile")[1])
        self.assertEqual({i["id"] for i in batch["items"]}, {"bp-000001", "bp-000002"})
        # exporting again does not repeat what is waiting
        code, out = self.main("export", "--task", "profile")
        self.assertEqual(self.result(out)["exported"], 0)
        # bp-000001 valid; bp-000002 answered badly (rejected), so the earlier good row stays
        bad = good_profile("bp-000002")
        bad["highlight"] = None
        common.write_json(batch_path.with_name("batch-001.out.json"), {"model": "test-model", "results": [good_profile("bp-000001"), bad]})
        code, out = self.main("ingest", "--task", "profile")
        self.assertEqual(code, 0)
        res = self.result(out)
        self.assertEqual((res["ok"], res["rejected"]), (1, 1))
        rows = common.by_id(common.read_jsonl(self.state / "profiles.jsonl"))
        self.assertEqual(rows["bp-000002"], old_good)
        self.assertEqual(rows["bp-000001"]["judged_by"], {"backend": "local", "model": "test-model", "prompt": batch["prompt_version"]})
        self.assertEqual(rows["bp-000001"]["input"], batch["items"][0]["input"] if batch["items"][0]["id"] == "bp-000001" else batch["items"][1]["input"])
        self.assertEqual(rows["bp-000001"]["harbor_format"]["value"], "authors")
        self.assertEqual(rows["bp-000001"]["evidence"]["tasks"][0], rows["bp-000001"]["read"]["pages"][0])
        self.assertEqual(rows["bp-000003"]["include"], "unreadable")
        self.assertTrue((self.work / "profile" / "done" / "batch-001.out.json").exists())
        # the rejected one is due again and goes into a new batch with a new number
        code, out = self.main("export", "--task", "profile")
        self.assertEqual(self.result(out)["exported"], 1)
        self.assertTrue((self.work / "profile" / "batch-002.json").exists())

    def test_changed_readme_makes_it_due(self):
        bench = self.bench("bp-000010", links=[{"url": "https://github.com/o/r", "kind": "code"}])
        self.write_benchmarks([bench])
        old = {"ok": True, "text": "Old README. " * 60, "files": ["tasks/", "README.md"]}
        self.cache.put("https://github.com/o/r", old)
        packet = packets.build(bench, self.cache)
        common.write_jsonl(self.state / "profiles.jsonl", [{"id": "bp-000010", "include": "yes", "input": packet["input"], "read": packet["read"],
                                                            "judged_at": "2026-11-01", "judged_by": {"prompt": queue.prompt("profile")[0]}}])
        code, out = self.main("export", "--task", "profile")
        self.assertEqual(self.result(out)["exported"], 0)            # README is young: nothing due, nothing fetched
        common.write_json(self.cache.path("https://github.com/o/r"), {"url": "https://github.com/o/r", "fetched": "2026-01-01", **old}, indent=None)
        with mock.patch.object(packets, "_repo", lambda repo: {"text": "New README with a task list. " * 30, "files": ["tasks/"]}):
            code, out = self.main("export", "--task", "profile")
        self.assertEqual(self.result(out)["exported"], 1)
        item = common.read_json(self.work / "profile" / "batch-001.json")["items"][0]
        self.assertIn("New README", item["text"])
        self.assertNotEqual(item["input"], packet["input"])

    def test_unreadable_never_replaces_good(self):
        common.write_jsonl(self.state / "profiles.jsonl", [{"id": "bp-000009", "include": "no", "why_not": "x"}])
        packet = {"id": "bp-000009", "input": "i", "read": {}}
        store.merge("profile", self.state, [packets.unreadable_row(packet, "local", "profile-1")])
        row = common.read_jsonl(self.state / "profiles.jsonl")[0]
        self.assertEqual(row["include"], "no")
        self.assertIn("last_attempt", row)

    def test_batches_are_split_by_size(self):
        items = [{"id": f"bp-{i}", "text": "x" * 150_000} for i in range(5)]
        paths = local._write_batches("profile", self.work, items, 8)
        self.assertEqual([len(common.read_json(p)["items"]) for p in paths], [2, 2, 1])


# ------------------------------------------------------------------ api backend

class Fake(http.server.BaseHTTPRequestHandler):
    replies: list = []            # (status, body) taken in order; the last one repeats
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})
        status, reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        data = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def chat(content) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content if isinstance(content, str) else json.dumps(content)}}]}


class TestApi(Scratch):
    def setUp(self):
        super().setUp()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        Fake.seen = []
        env = {"OPENAI_BASE_URL": f"http://127.0.0.1:{self.server.server_port}", "OPENAI_API_KEY": "test-key",
               "OPENAI_MODEL": "fake-model", "OPENAI_MAX_TOKENS": "", "OPENAI_THINKING": "",
               "OPENAI_REASONING_EFFORT": ""}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.enterContext(mock.patch("time.sleep"))
        self.seed_paper("2611.00001")
        self.seed_paper("2611.00002")
        self.write_benchmarks([self.bench("bp-000001", "2611.00001", "2026-11-02"), self.bench("bp-000002", "2611.00002", "2026-11-01")])

    def test_requested_effort_is_sent_and_never_silently_removed(self):
        os.environ.update(OPENAI_REASONING_EFFORT="high", OPENAI_MAX_TOKENS="8000")
        Fake.replies = [(200, chat("done")), (400, {"error": "reasoning_effort unsupported"})]
        details = {}
        self.assertEqual(api.complete("system", "request", details=details), "done")
        self.assertEqual((details["effort"], details["max_tokens"]), ("high", 8000))
        with self.assertRaises(api.CallError):
            api.complete("system", "request")
        self.assertEqual(len(Fake.seen), 2)
        for call in Fake.seen:
            self.assertEqual(call["body"]["reasoning_effort"], "high")
            self.assertEqual(call["body"]["max_completion_tokens"], 8000)

    def test_profile_retries_bad_json_and_only_increases_budget_after_length(self):
        log = self.tmp / "profile.usage.jsonl"
        bad, short = chat("private malformed reply"), chat("")
        bad["choices"][0]["finish_reason"] = "stop"
        short["choices"][0]["finish_reason"] = "length"
        short["usage"] = {"completion_tokens": 500, "completion_tokens_details": {"reasoning_tokens": 480}}
        Fake.replies = [(200, bad), (200, short), (200, chat(good_profile()))]
        with mock.patch.dict(os.environ, {"BP_USAGE_FILE": str(log), "OPENAI_MAX_TOKENS": "500"}):
            code, out = self.main("run", "--task", "profile", "--limit", "1")
        self.assertEqual((code, self.result(out)["ok"]), (0, 1))
        requests = [r["body"] for r in Fake.seen]
        self.assertEqual([r["max_tokens"] for r in requests], [500, 500, 1000])
        self.assertTrue(all(r["messages"] == requests[0]["messages"] for r in requests))
        rows = common.read_jsonl(log)
        self.assertEqual([r["attempt"] for r in rows], [1, 2, 3])
        self.assertEqual([rows[1][k] for k in ("benchmark", "finish_reason", "output", "reasoning")],
                         ["bp-000001", "length", 500, 480])
        self.assertNotIn("private malformed reply", log.read_text())
        with gzip.open(records.directory(self.state) / "profile.jsonl.gz", "rt") as stream:
            calls = [json.loads(line) for line in stream]
        self.assertEqual([c["attempt"] for c in calls], [1, 2, 3])
        self.assertEqual(len({c["request_id"] for c in calls}), 1)
        self.assertIn("no JSON", calls[0]["error"])
        self.assertEqual(calls[1]["error"], "truncated reply")
        self.assertIsNone(calls[2]["error"])
        self.assertNotIn("test-key", json.dumps(calls))

    def migrate(self, *, resumed=False):
        old = [dict(id=bid, judged_by={"prompt": "profile-3"}, include="yes", read={"paper": True})
               for bid in ("bp-000001", "bp-000002")]
        if resumed:
            cached = self.bench("cached", "2611.00001")
            self.write_benchmarks([*queue.benchmarks(self.state), cached])
            old.append(store.stamp("profile", good_profile("cached"), "api", "fake", queue.prompt("profile")[0],
                                   packets.build(cached, self.cache)))
        common.write_jsonl(self.state / "profiles.jsonl", old)
        return self.main("run", "--task", "profile", "--backfill", "--finalize-backfill", "--workers", "1")

    def test_backfill_finishes_other_profiles_before_the_last_retry(self):
        a, b = "bp-000001", "bp-000002"
        Fake.replies = [(200, chat("{")), (200, chat("{")), (200, chat(good_profile(b))), (200, chat(good_profile(a)))]
        code, out = self.migrate()
        self.assertEqual((code, self.result(out)["attempted"]), (0, 2))
        prompts = [r["body"]["messages"][1]["content"] for r in Fake.seen]
        self.assertEqual([json.loads(p).get("id") for p in prompts], [a, a, b, a])
        self.assertEqual(backfill.selection(self.tmp, None), [])

    def test_inadequate_source_is_a_reading_but_unparseable_replies_stay_due(self):
        Fake.replies = [(200, chat({"include": "unreadable", "why_not": "Only a title."})), (200, chat("{"))]
        code, out = self.migrate(resumed=True)
        self.assertEqual((code, self.result(out)["failed"], len(Fake.seen)), (0, 1, 4))
        self.assertEqual(backfill.selection(self.tmp, None), ["bp-000002"])
        st = priority.load(self.state)
        row = st["profiles"]["bp-000001"]
        self.assertEqual((export.state_of({}, row), row["why_not"]), ("unreadable", "Only a title."))
        self.assertEqual(st["profiles"]["bp-000002"]["judged_by"]["prompt"], "profile-3")
        version, _ = queue.prompt("profile")
        later = common.today() + dt.timedelta(days=queue.RETRY_UNREADABLE_DAYS + 1)
        self.assertEqual(queue.profile_reason(st["by_id"]["bp-000001"], row, version, self.cache, later), "retry")

    def test_resumed_pass_never_counts_bad_replies_as_finished(self):
        Fake.replies = [(200, chat("{"))]
        code, _ = self.migrate(resumed=True)
        self.assertEqual((code, len(Fake.seen)), (1, 6))
        self.assertEqual(backfill.selection(self.tmp, None), ["bp-000001", "bp-000002"])
        self.assertEqual(backfill.selection(self.tmp, None, reviewed=True), ["cached"])

    def test_endpoint_failure_does_not_retire_profiles(self):
        Fake.replies = [(200, chat(""))] * 3 + [(503, {})]
        self.migrate(resumed=True)
        self.assertEqual(backfill.selection(self.tmp, None), ["bp-000001", "bp-000002"])

    def test_failed_pass_keeps_previous_profiles(self):
        for response, expected in [((401, {}), 3), ((200, chat("")), 1)]:
            Fake.replies = [(200, chat(""))] * 3 + [response]
            code, _ = self.migrate()
            self.assertEqual(code, expected)
            self.assertEqual(backfill.selection(self.tmp, None), ["bp-000001", "bp-000002"])

    def test_backfill_reviews_facts_once_and_leaves_scores_separate(self):
        bid = "bp-000002"
        old = dict(id=bid, judged_by={"prompt": "profile-3"}, include="yes", read={"paper": True})
        common.write_jsonl(self.state / "profiles.jsonl", [old])
        Fake.replies = [(200, chat(good_profile(bid)))]
        for _ in range(2):
            code, out = self.main("run", "--task", "profile", "--backfill", "--ids", bid)
            self.assertEqual(code, 0, out)
        self.assertEqual(len(Fake.seen), 1)
        row, = common.read_jsonl(self.state / "profiles.jsonl")
        self.assertEqual((row["area"], row["sub"]), (7, "Finance & Economics"))
        self.assertEqual(row["evidence"]["tasks"][0], "https://arxiv.org/html/2611.00002")
        self.assertNotIn("best_reported", row)

    def test_deadline_leaves_unstarted_items_due(self):
        with mock.patch.dict(os.environ, {"BP_PROFILE_DEADLINE": "1"}):
            code, out = self.main("run", "--task", "profile", "--limit", "0")
        self.assertEqual(code, 0)
        self.assertIn('"deferred": 2', out)
        self.assertFalse(Fake.seen)
        self.assertFalse((self.state / "profiles.jsonl").exists())

    def test_all_due_and_summary_only(self):
        self.write_benchmarks([self.bench(str(i), summary="s" * 500) for i in range(165)])
        code, out = self.main("run", "--task", "profile", "--limit", "0")
        self.assertEqual(code, 0)
        rows = common.read_jsonl(self.state / "profiles.jsonl")
        self.assertEqual(len(rows), 165)
        self.assertEqual({r["include"] for r in rows}, {"unreadable"})
        self.assertFalse(Fake.seen)

    def test_profile_run(self):
        Fake.replies = [(429, {"error": {"message": "rate limited, slow down"}}),
                        (200, chat("Here it is:\n```json\n" + json.dumps(good_profile("bp-000001")) + "\n```"))]
        code, out = self.main("run", "--task", "profile", "--limit", "1", "--workers", "1")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.result(out)["ok"], 1)
        self.assertEqual(len(Fake.seen), 2)
        self.assertEqual(Fake.seen[0]["path"], "/v1/chat/completions")
        self.assertEqual(Fake.seen[0]["auth"], "Bearer test-key")
        self.assertEqual(Fake.seen[1]["body"]["messages"][0]["content"], queue.prompt("profile")[1])
        self.assertIn("Tasks are distributed in Harbor format.", Fake.seen[1]["body"]["messages"][1]["content"])
        row = common.read_jsonl(self.state / "profiles.jsonl")[0]
        self.assertEqual(row["judged_by"], {"backend": "api", "model": "fake-model", "prompt": queue.prompt("profile")[0]})
        self.assertEqual(row["read"]["pages"], ["https://arxiv.org/html/2611.00001"])

    def test_no_credit_stops_at_once(self):
        Fake.replies = [(403, {"error": {"message": "Insufficient user quota, remaining quota: $-6.67", "type": "new_api_error"}})]
        code, out = self.main("run", "--task", "profile", "--workers", "1")
        self.assertEqual(code, 3)
        res = self.result(out)
        self.assertEqual((res["refused"], res["not_asked"], res["ok"]), (1, 2, 0))
        self.assertEqual(len(Fake.seen), 1)                        # no retry, no second benchmark
        self.assertFalse((self.state / "profiles.jsonl").exists())

    def test_rejected_key_stops(self):
        Fake.replies = [(401, {"error": {"message": "invalid api key"}})]
        code, out = self.main("run", "--task", "profile", "--workers", "1")
        self.assertEqual((code, self.result(out)["refused"], len(Fake.seen)), (3, 1, 1))

    def test_quota_429_stops(self):
        Fake.replies = [(429, {"error": {"code": "insufficient_quota", "message": "You exceeded your current quota"}})]
        code, _ = self.main("run", "--task", "profile", "--workers", "1")
        self.assertEqual((code, len(Fake.seen)), (3, 1))

    def test_other_errors_fail_one_and_go_on(self):
        Fake.replies = [(400, {"error": {"message": "bad request"}}), (200, chat(good_profile("bp-000002")))]
        code, out = self.main("run", "--task", "profile", "--workers", "1")
        res = self.result(out)
        self.assertEqual((code, res["failed"], res["ok"]), (0, 1, 1))

    def test_not_configured(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            code, _ = self.main("run", "--task", "profile", "--workers", "1")
        self.assertEqual(code, 3)
        self.assertEqual(Fake.seen, [])

    def test_screen_run(self):
        common.write_jsonl(self.tmp / "candidates.jsonl",
                           [{"rid": "r-a", "title": "A-Bench", "summary": "A benchmark.", "first_seen": "2026-11-02"},
                            {"rid": "r-b", "title": "A method", "summary": "A method.", "first_seen": "2026-11-01"},
                            {"rid": "r-c", "title": "C", "summary": "?", "first_seen": "2026-11-01"}], key="rid")
        Fake.replies = [(200, chat([{"id": "r-a", "bench": True, "why": "Agents fix bugs.", "name": "A-Bench", "mode": "agentic", "area": 1, "sub": "Repo issue/test", "mm": False},
                                    {"id": "r-b", "bench": False, "why": "A method paper."}]))]
        code, out = self.main("run", "--task", "screen", "--workers", "1")
        res = self.result(out)
        self.assertEqual((code, res["ok"], res["rejected"]), (0, 2, 1))    # r-c got no answer and stays due
        rows = common.by_id(common.read_jsonl(self.state / "screen.jsonl"))
        self.assertEqual(set(rows), {"r-a", "r-b"})
        self.assertEqual(rows["r-a"]["judged_by"]["backend"], "api")
        self.assertIn("RECORDS", Fake.seen[0]["body"]["messages"][1]["content"])


if __name__ == "__main__":
    unittest.main()
