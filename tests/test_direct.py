import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common, priority, resolve, signals
from bp.collect import announcements, boards
from bp.judge import queue, scores

DAY = dt.date(2026, 12, 22)
PAGE = """<h1>Data Tasks 1.0 Benchmark</h1><p>Background</p>
<p>70 tasks. Each task must pass all tests. Three runs per task with Agent X.</p>
<p>Methodology</p><div>Model A (Max) scores the highest on Data Tasks 1.0 with a score of 82.9%, followed by Model B</div>
<div>Output Tokens Used</div><p>Model Z used 9950 tokens</p>"""


class Boards(unittest.TestCase):
    def test_methodology_has_value_even_without_a_leader(self):
        page = "<h1>Survey v1.1: Personality</h1><p>Background</p><p>Traits are compared in pairs.</p><p>Methodology</p>"
        entry = boards.artificial_analysis(boards.AA + "/survey", page)
        self.assertEqual(entry["name"], "Survey v1.1")
        self.assertIn("compared in pairs", entry["context"])
        self.assertEqual(entry["scores"], [])

    def test_labeled_leader_includes_method_and_no_invented_date(self):
        url = boards.AA + "/data-tasks"
        board = boards.artificial_analysis(url, PAGE)
        self.assertIn("Three runs", board["context"])
        self.assertNotIn("9950", board["context"])
        self.assertEqual(board["name"], "Data Tasks 1.0")
        row, = board["scores"]
        self.assertEqual((row["score"], row["unit"], row["model"]), (82.9, "percent", "Model A (Max)"))
        self.assertNotIn("date", row)
        self.assertNotIn("unit", boards.artificial_analysis(url, PAGE.replace("82.9%", "73"))["scores"][0])
        rating = boards.artificial_analysis(url, PAGE.replace("82.9%", "1,234.5"))["scores"][0]
        self.assertEqual(rating["score"], 1234.5)
        self.assertNotIn("unit", rating)
        with self.assertRaises(ValueError):
            boards.artificial_analysis(url, "<p>Costs fell by 72%</p>")

    def test_a_matched_board_can_restore_project_sources_without_linking_a_harness(self):
        html = PAGE + ('<a href="https://data-tasks.ai/">Website</a>'
                       '<a href="https://github.com/lab/data-tasks">Repository</a>'
                       '<a href="https://github.com/lab/harness">Harness</a>'
                       '<a href="https://github.com/lab/data-tasks/blob/main/task">Example</a>')
        url = boards.AA + "/data-tasks"
        board = boards.artificial_analysis(url, html)
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            common.write_jsonl(state / "benchmarks.jsonl", [{"id": "b", "name": "Data Tasks"}])
            common.write_json(state / "boards.json", {"pages": {url: {"data": [board]}}})
            links = resolve.load_found(state / "found_links.jsonl")["b"]
            self.assertEqual(resolve.derived(links)["repo"], "lab/data-tasks")
            self.assertEqual(links[0]["url"], "https://data-tasks.ai")
        html += '<a href="https://github.com/another/data-tasks">Fork</a>'
        self.assertEqual(boards.project_links(html, "Data Tasks"), ["https://data-tasks.ai"])

    def test_rotation_reserves_discovery_budget_and_preserves_publisher_order(self):
        source = '<a href="/evaluations/z"></a><a href="/evaluations/a"></a>'
        hub = [{"slug": "lab/a"}, {"slug": "lab/b"}]
        known = {boards.HUB_PAGE + "/lab/b"}
        with patch.object(common, "fetch_text", side_effect=[source, PAGE, "", ""]) as fetch:
            state, _ = boards.refresh({}, hub, DAY, limit=1, known=known)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [boards.AA, boards.AA + "/z", *known, boards.HUB_PAGE + "/lab/a"])
        with patch.object(common, "fetch_text", side_effect=[source, PAGE, ""]):
            state, _ = boards.refresh(state, hub, DAY + dt.timedelta(days=1), limit=1, known=known)
        self.assertEqual(len(list(boards.entries(state))), 2)

    def test_hub_reads_all_pages_without_counting_trials_as_tasks(self):
        slug = "project/data-tasks"
        html = '<a href="/orgs/project/datasets/data-tasks/latest/leaderboards/custom/entries/abc">Results</a>'
        self.assertEqual(boards.hub_names(slug, html), ["custom"])
        self.assertEqual(boards.hub_names("project/other", html), [])
        definition = dict(package=slug, name="custom", title="Data Tasks v1",
                          description="Three trials per task", rank_by=[dict(accessor="metrics.pass", direction="desc")],
                          columns=[dict(accessor="metrics.pass", header="Pass rate", display_accessor="metrics.display")])
        requests = []

        def reply(url, **kwargs):
            query = json.loads(kwargs["data"])
            requests.append(query["page"])
            row = dict(id=str(query["page"]), metadata={"agent_display": {"label": "X"}, "model_display": {"label": "Y"}},
                       metrics={"pass": 78.095, "display": "**78.1%** +/- 2.9%", "tasks": 210},
                       n_trials=210, status="display")
            return {"leaderboard": definition, "rows": [row, dict(row, status="hidden")], "pagination": {"total_pages": 2}}

        with patch.object(common, "fetch_json", side_effect=reply):
            board = boards.hub_board(slug, "custom")
        self.assertEqual(requests, [1, 2])
        self.assertEqual(len(board["scores"]), 2)
        row = board["scores"][0]
        self.assertEqual((row["score"], row["trials"], row["unit"]), (78.095, 210, "percent"))
        self.assertNotIn("denominator", row)
        self.assertTrue(row["url"].endswith("/entries/1"))

    def test_unavailable_source_preserves_evidence_and_does_not_requeue_a_check(self):
        url = boards.AA + "/data-tasks"
        with patch.object(common, "fetch_text", side_effect=['<a href="/evaluations/data-tasks">', PAGE]):
            state, _ = boards.refresh({}, [], DAY)
        tomorrow = DAY + dt.timedelta(days=1)
        with patch.object(common, "fetch_text", side_effect=["", ""]):
            again, stats = boards.refresh(state, [], tomorrow)
        self.assertEqual(stats["failed"], 2)
        self.assertEqual(again["pages"][url]["success"], DAY.isoformat())
        self.assertEqual(again["pages"][url]["checked"], tomorrow.isoformat())
        self.assertEqual(list(boards.entries(state)), list(boards.entries(again)))
        bench = {"id": "one", "name": "Data Tasks"}
        st = dict(benchmarks=[bench], by_id={"one": bench}, model_cards={}, leaderboards={}, direct=state,
                  profiles={"one": {"read": {"paper": True}, "include": "yes",
                                    "judged_by": {"prompt": queue.PROFILE_VERSION}}}, score_reviews={})
        batch, = scores.batches(st, priority.mentions(st, DAY), DAY)
        key, = batch[1]
        st["score_reviews"][key] = {"fields": {"reason": "Done"}}
        again["pages"][url]["success"] = tomorrow.isoformat()
        st["direct"] = again
        ment = priority.mentions(st, tomorrow)
        self.assertFalse(list(scores.batches(st, ment, tomorrow)))
        scores.apply_reviews(st, ment)
        self.assertEqual(ment["one"]["scores"][0]["observed"], tomorrow.isoformat())


class RepositoryWatch(unittest.TestCase):
    def test_release_watch_refreshes_the_repository_only(self):
        bench = dict(id="a", name="Example", repo="lab/example", arxiv="1000.00001", hf_dataset="lab/data")
        profile = dict(id="a", include="yes", release={"tasks": "not_released"})
        old = dict(id="a", checked="2026-12-21", citations={"count": 17}, hf={"likes": 13})
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            for name, row in [("benchmarks", bench), ("profiles", profile), ("signals", old)]:
                common.write_jsonl(state / f"{name}.jsonl", [row])
            with (patch.object(signals, "github", return_value={"stars": 3}) as gh,
                  patch.object(signals, "semantic_scholar") as papers,
                  patch.object(signals, "hugging_face") as hf):
                for _ in range(2):
                    signals.main(["--state-dir", folder, "--today", DAY.isoformat()])
            gh.assert_called_once_with(bench["repo"])
            papers.assert_not_called()
            hf.assert_not_called()
            saved, = common.read_jsonl(state / "signals.jsonl")
            self.assertEqual(saved, dict(old, github={"stars": 3}, repo_checked=DAY.isoformat()))

    def test_unavailable_repository_leaves_other_signals_intact(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            old = dict(id="a", checked="2026-12-21", citations={"count": 17})
            common.write_jsonl(state / "benchmarks.jsonl", [dict(id="a", repo="lab/example")])
            common.write_jsonl(state / "signals.jsonl", [old])
            common.write_jsonl(state / "profiles.jsonl", [dict(id="a", release={"tasks": "not_released"})])
            with patch.object(signals, "github", return_value=None):
                signals.main(["--state-dir", folder, "--today", DAY.isoformat()])
            self.assertEqual(common.read_jsonl(state / "signals.jsonl"), [dict(old, repo_checked=DAY.isoformat())])


class Releases(unittest.TestCase):
    def test_first_party_columns_and_article_dates_stay_bound_to_their_source(self):
        url = "https://example.org/news"
        html = b'<a href="/release"><h2>Introducing Alpha 4 and Beta 2</h2></a><a href="//other.org">Meet Other</a>'
        article, = announcements.news(url, html)
        self.assertEqual(article[0], "https://example.org/release")
        table = b"""<time datetime="2026-10-02"></time>
        <table><tr><th></th><th>Alpha 4</th><th>Beta 2</th><th>Comparison 1</th></tr>
        <tr><td>Reasoning Example Bench Pro 2.0</td><td>42.1% $0.19</td><td>39%</td><td>100%</td></tr></table>"""
        entry = announcements.candidates(table, "Lab", *article, {"examplebench": "a", "examplebenchpro": "b"})
        self.assertEqual(entry["card"]["published"], "2026-10-02")
        self.assertEqual(entry["card"]["model"], "Alpha 4 / Beta 2")
        self.assertEqual(entry["targets"], ["b"])
        self.assertIsNone(announcements.candidates(table, "Lab", article[0], "Introducing Different", None,
                                                   {"examplebench": "a"}))

    def test_a_discovery_does_not_seed_a_card_mention_or_duplicate_a_registered_release(self):
        url = "https://example.org/release"
        direct = {"url": url, "model": "Model", "published": DAY.isoformat()}
        registry = [{"radar_id": "one", "name": "Demo", "cards": []}]
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            common.write_json(state / "announcements.json", {"articles": {url: {"card": direct, "targets": ["one"]}}})
            self.assertEqual(announcements.entries(state, registry)[0]["cards"], [direct])
            self.assertEqual(registry[0]["cards"], [])
            registry[0]["cards"].append(dict(direct, url=url + "/"))
            self.assertEqual(announcements.entries(state, registry), registry)
