import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common, scoring
from bp.collect import evidence, reports
from bp.judge import packets, queue, records, release_material, scores


class SourceDiscovery(unittest.TestCase):
    def test_supplementary_downloads_do_not_fill_the_release_cache(self):
        url = "https://example.org/source"
        with tempfile.TemporaryDirectory() as tmp, patch.object(common, "WORK", Path(tmp) / "work"), \
                patch.object(common, "RAW", Path(tmp) / "raw"), \
                patch("urllib.request.urlopen", return_value=io.BytesIO(b"source")) as fetch:
            self.assertEqual(evidence.read(url), b"source")
            self.assertEqual(evidence.read(url), b"source")
            fetch.assert_called_once()
            self.assertFalse(reports.cache_path(url).exists())

    def test_linked_project_and_older_board_are_discovered_from_primary_material(self):
        url = "https://lab.github.io/example/"
        old = "https://hub.harborframework.com/datasets/lab/example/2?tab=leaderboard&leaderboard=2-0"
        other = "https://another.github.io/baseline/"
        docs = {"s1": {"url": "paper", "text": f"[results]({url}#scores) {other} {url} {old}"}}
        self.assertEqual(list(evidence.project_links(docs, ["Example"])), [(url, None), (old, ("lab/example", "2-0"))])

    def test_linked_tables_use_the_resolved_project_revision_once(self):
        base = evidence.SPACES + "lab/"
        board = base + "Example-results"
        alias = base + "Example"
        docs = {"s1": {"url": "paper", "text": f"{alias}/tree/main {board} {base}unrelated"}}
        links = dict(evidence.project_links(docs, ["Example"]))
        self.assertEqual(list(links), [alias, board])
        info = {"id": "lab/Example-results", "sha": "abc",
                "siblings": [{"rfilename": p} for p in ["app.py", "results/a b.csv", "data.json"]]}
        csv = board + "/resolve/abc/results/a%20b.csv"
        def read(url):
            if "/api/spaces/" in url:
                return json.dumps(info).encode()
            self.assertEqual(url, csv)
            return b"model,score\nA,3"
        refs = {url: {"x": None} for url in links}
        with patch.object(evidence, "read", read), tempfile.TemporaryDirectory() as tmp:
            doc, = evidence.linked_documents([{"id": "x", "name": "Example"}], refs)
            saved = evidence.save_document(Path(tmp), doc)
            self.assertEqual((saved["url"], saved["tables"]), (board, 1))
            source = records.sources(Path(tmp), saved["input"], {})
            self.assertEqual(source["s2"]["url"], csv)
            self.assertIn("A,3", source["s2"]["text"])

    def test_static_project_pages_are_read_without_running_scripts(self):
        url = evidence.SPACES + "lab/Example"
        info = {"id": "lab/Example", "sha": "abc", "siblings": [{"rfilename": "index.html"}]}
        page = b"<p>Results from the main study</p><script>ignore()</script>"
        with patch.object(evidence, "read", side_effect=[json.dumps(info).encode(), page]):
            doc = evidence.space_table(url)
        self.assertEqual(doc["page_url"], url + "/resolve/abc/index.html")
        self.assertIn("main study", doc["text"])
        self.assertNotIn("ignore", doc["text"])

    def test_one_family_shares_material_but_each_id_keeps_a_separate_queue(self):
        catalogue = [dict(id="root", name="DemoBench"),
                     dict(id="child", name="DemoBench 2", parent="root", relation="version")]
        table = dict(name="DemoBench", source="board", url="https://example.org/board",
                     scores=[dict(model="A", score=5, run_source="https://example.org/study")])
        profiles = [dict(id=b["id"], read=dict(paper=True), include="yes",
                         judged_by=dict(prompt=queue.PROFILE_VERSION)) for b in catalogue]
        with tempfile.TemporaryDirectory() as tmp, patch.object(evidence, "papers", return_value=[]), \
                patch.object(evidence, "read", return_value=b"<p>DemoBench 2 result</p>") as get:
            state = Path(tmp)
            common.write_jsonl(state / "benchmarks.jsonl", catalogue)
            common.write_jsonl(state / "profiles.jsonl", profiles)
            common.write_json(state / "leaderboards.json", {"benchmarks": [table]})
            ids = state / "ids"
            ids.write_text("child\n")
            args = ["--state-dir", tmp]
            evidence.main([*args, "--ids-file", str(ids)])
            first, = common.read_jsonl(state / "score_sources.jsonl")
            self.assertEqual(first["id"], "child")
            self.assertEqual(first["documents"][0]["url"], "https://example.org/study")
            evidence.main(args)
            rows = common.read_jsonl(state / "score_sources.jsonl")
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["documents"][0]["input"], rows[1]["documents"][0]["input"])
            get.reset_mock()
            evidence.main([*args, "--all"])
            get.assert_not_called()
            later = common.today() + dt.timedelta(days=8)
            with patch.object(common, "today", return_value=later):
                evidence.main([*args, "--all", "--backfill"])
                get.assert_not_called()
                evidence.main(args)
                get.assert_called_once()
            get.reset_mock()
            table["scores"][0]["run_source"] = "https://example.org/updated"
            common.write_json(state / "leaderboards.json", {"benchmarks": [table]})
            evidence.main(args)
            get.assert_called_once_with("https://example.org/updated")

    def test_board_method_and_its_published_scoring_file_stay_addressable(self):
        page = '<a href="/methodology">Results</a>'
        method = b'<p>Protocol</p><a href="https://github.com/team/study">Code</a>'
        tree = dict(sha="abc", tree=[dict(type="blob", path="src/score.py")])
        with patch.object(common, "fetch_json", return_value=tree), \
                patch.object(evidence, "read", side_effect=[method, b"return correct / total"]):
            entries = list(evidence.methods("https://example.org/results", page))
        self.assertEqual(entries[0][0], "https://example.org/methodology")
        self.assertEqual(entries[1], ("https://raw.githubusercontent.com/team/study/abc/src/score.py",
                                      "return correct / total"))

    def test_follow_source_once_across_runs_and_capture_the_original_edition(self):
        bench = {"id": "e", "name": "Example"}
        rows = [{"run_source": "http://arxiv.org/abs/2101.01234v2"},
                {"run_source": "https://arxiv.org/pdf/2101.01234v2.pdf"}]
        with patch.object(reports, "read", return_value=b"<p>Example table</p>") as read:
            paper, = evidence.collect([bench], [dict(name="Example", scores=rows)])
        read.assert_called_once()
        self.assertEqual(read.call_args.args, ("https://arxiv.org/pdf/2101.01234v2",))
        self.assertEqual(paper["benchmark"], "e")
        self.assertEqual(reports.document_url("https://huggingface.co/a/b/blob/main/paper.pdf"),
                         "https://huggingface.co/a/b/resolve/main/paper.pdf")

    def test_live_results_distinguish_run_dates_from_model_release_dates(self):
        entry = dict(source_id="example", scores=[dict(url="https://api.zeroeval.com/leaderboard/benchmarks/example")])
        table = dict(benchmark_id="example", max_score=1, entries=[
            dict(model_id="one", model_name="Model", benchmark_score=0.37, release_date="2026-10-01",
                 self_reported=True)])
        with patch.object(evidence.common, "fetch_json", return_value=table):
            evidence.live_board(entry)
        row, = entry["scores"]
        self.assertEqual(row["model_released"], "2026-10-01")
        self.assertEqual(row["scale"], 1)
        self.assertTrue(row["self_reported"])
        self.assertIsNone(row["date"])

    def test_distant_method_and_result_mentions_survive_page_budget(self):
        pages = {f"page-{i}": {"text": "intro " * 450 + f"Example measurement {i}" + " notes" * 670}
                 for i in range(6)}
        selected = release_material.select(pages, ["Example"])
        self.assertLessEqual(sum(len(b["text"]) for b in selected.values()), release_material.LIMIT)
        for i in range(6):
            self.assertIn(f"Example measurement {i}", selected[f"page-{i}"]["text"])

    def test_a_run_exception_can_change_population_without_changing_the_table(self):
        row = dict(source="leaderboard", label="Demo", score=80)
        target = dict(populations={"main": {}, "pilot": {}})
        answer = dict(ids=["all"], scope="overall", population="main", measure="task_success",
                      setting="standard_model", direction="higher_is_better", unit="percent", primary=True,
                      reason="Official evaluation")
        change = dict(ids=["R2"], population="pilot", reason="Pilot group")
        rows = {"a": row, "b": row}
        decisions = scores.table_decisions([answer, change], {"R1": "a", "R2": "b"}, target, rows)
        self.assertEqual([v["population"] for v in decisions.values()], ["main", "pilot"])

    def test_card_discovery_preserves_publisher_table_and_can_reach_multiple_targets(self):
        lead = dict(model_id="first", org="Group", self_reported=True)
        recent = dict(lead, model_id="recent", model_released="2026-04-03")
        entry = dict(top=lead, scores=[lead, recent])
        hits = [[{"id": "Other/first"}, {"id": "Group/First"}], [{"id": "group/recent"}]]
        with patch.object(evidence.common, "fetch_json", side_effect=hits):
            urls = list(evidence.model_cards(entry))
        self.assertEqual([u.split("/")[4] for u in urls], ["First", "recent"])
        body = b"Three tasks per trial.\n| Study | Original | Revised |\n| One | 50 | 20 |\n| Two | 15 | 40 |"
        benchmarks = [dict(id=i, name=i) for i in ("One", "Two", "Three")]
        with patch.object(reports, "read", return_value=body):
            articles = list(evidence.linked_documents(benchmarks, {urls[0]: {"One": None}}))
        self.assertEqual([a["benchmark"] for a in articles], ["One", "Two"])
        with tempfile.TemporaryDirectory() as tmp:
            saved = evidence.save_document(Path(tmp), articles[0])
            self.assertNotIn("text", saved)
            original = records.sources(Path(tmp), saved["input"])["s1"]
            self.assertEqual(original["text"], body.decode())
            self.assertEqual(original["kind"], "model card")

    def test_archived_linked_paper_is_read_once_when_a_project_has_no_direct_paper(self):
        url = "https://example.org"
        bench = dict(id="work", name="Work", links=[dict(kind="web", url=url)])
        source = {"ok": True, "text": "https://arxiv.org/abs/2501.12345 https://arxiv.org/pdf/2501.12345"}
        paper = {"url": "https://arxiv.org/pdf/2501.12345", "text": "The complete test has 300 cases."}
        with tempfile.TemporaryDirectory() as tmp, patch.object(packets, "paper", return_value=paper) as fetch:
            cache = packets.Cache(Path(tmp), offline=True)
            cache.put(url, source)
            packet = packets.build(bench, cache)
            self.assertEqual(fetch.call_count, 1)
            self.assertIn(paper["text"], packet["text"])
            self.assertIn(paper["url"], packet["read"]["pages"])

    def test_uncertainty_on_another_population_does_not_reopen_the_main_score(self):
        row = dict(excluded="incomplete evidence", measure="task_success", primary=True, scope="overall",
                   score=0.9, scale=1, unit="fraction", population="alternate")
        self.assertIsNone(scoring.follow_up([row], None))
        self.assertEqual(scoring.follow_up([dict(row, population="main")], None)["pct"], 90)

    def test_table_footnotes_and_results_survive_repeated_headings(self):
        rows = [f"<table><caption>M{i}</caption><tr><th>Example</th></tr><tr><td>{i}%</td></tr></table>"
                for i in range(75)]
        page = ("".join(rows) + "<p>All runs use the test split.</p>").encode()
        with patch.object(reports, "read", return_value=page):
            doc, = evidence.linked_documents([dict(id="t", name="Example")], {"https://example.org": {"t": None}})
        self.assertIn("74%", doc["text"])
        self.assertIn("All runs use the test split.", doc["text"])
