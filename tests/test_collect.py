"""Collect stage, without the network: the YAML reader, the arXiv replace rule and score sources.

    python3 -m unittest tests.test_collect
"""
from __future__ import annotations

import datetime as dt
import http.client
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from bp.collect import radar, sources
from bp.collect.radar import YamlError, parse_yaml


class YamlReader(unittest.TestCase):
    def test_shared_report_date(self):
        rows = parse_yaml("- reported_at: &d 2026-11-03\n- reported_at: *d\n- reported_at: '*d'\n")
        self.assertEqual([r["reported_at"] for r in rows], ["2026-11-03", "2026-11-03", "*d"])

    def test_manifest_shape(self):
        text = """\
# a header comment
schema_version: 1

snapshots:
  - id: aider_2026-11-27
    source: Aider
    source_url: https://github.com/Aider-AI/aider#readme
    crawled_at: "2026-11-27T15:40:00Z"
    description: >-
      First line of a folded
      paragraph.

      Second paragraph.
    # a comment between keys
    benchmark_count: 3
    adapter_options:
      first_public_evidence:
        "2607.05155": https://edge-bench.org/
      ids: [a, "b, c", 'd''e']
    columns:
      model: model_name   # trailing comment
      row_id: run_id
  - id: second
    benchmark_count: 0.5
    empty:
    flag: true
"""
        data = parse_yaml(text)
        self.assertEqual(data["schema_version"], 1)
        first, second = data["snapshots"]
        self.assertEqual(first["source_url"], "https://github.com/Aider-AI/aider#readme")
        self.assertEqual(first["crawled_at"], "2026-11-27T15:40:00Z")
        self.assertEqual(first["description"], "First line of a folded paragraph.\nSecond paragraph.")
        self.assertEqual(first["benchmark_count"], 3)
        self.assertEqual(first["adapter_options"]["first_public_evidence"], {"2607.05155": "https://edge-bench.org/"})
        self.assertEqual(first["adapter_options"]["ids"], ["a", "b, c", "d'e"])
        self.assertEqual(first["columns"], {"model": "model_name", "row_id": "run_id"})
        self.assertEqual(second, {"id": "second", "benchmark_count": 0.5, "empty": None, "flag": True})

    def test_lists_at_key_indent_and_literal_block(self):
        text = """\
model_cards:
- id: card
  benchmarks:
  - swe_bench
  - hle
  published: 2025-08-07
  note: |
    line one
    line two
- id: other
  benchmarks: []
"""
        data = parse_yaml(text)
        self.assertEqual(data["model_cards"][0]["benchmarks"], ["swe_bench", "hle"])
        self.assertEqual(data["model_cards"][0]["published"], "2025-08-07")    # dates stay text
        self.assertEqual(data["model_cards"][0]["note"], "line one\nline two\n")
        self.assertEqual(data["model_cards"][1]["benchmarks"], [])

    def test_plain_scalar_continued(self):
        data = parse_yaml("caveat: a long plain value\n  that runs on\nnext: x\n")
        self.assertEqual(data, {"caveat": "a long plain value that runs on", "next": "x"})

    def test_bad_indent_is_an_error(self):
        with self.assertRaises(YamlError):
            parse_yaml("a: 1\n   b: 2\n")


class ReplaceRule(unittest.TestCase):
    def test_not_smaller(self):
        self.assertTrue(sources.should_replace(None, 0))       # no file yet: write even an empty day
        self.assertTrue(sources.should_replace(40, 40))
        self.assertTrue(sources.should_replace(0, 79))
        self.assertFalse(sources.should_replace(79, 0))       # arXiv not yet listing: keep what we had
        self.assertFalse(sources.should_replace(50, 49))

    def test_suspicious_days(self):
        sat, sun, mon, tue = (dt.date(2026, 11, d) for d in (14, 15, 16, 17))
        counts = {sat: 18, sun: 15, mon: 49, tue: 0, dt.date(2026, 11, 18): 50, dt.date(2026, 11, 19): 3}
        self.assertEqual(sources.suspicious_days(counts, "arxiv"), [tue, dt.date(2026, 11, 19)])
        hf = {sat: 0, sun: 0, mon: 30, tue: 0}
        self.assertEqual(sources.suspicious_days(hf, "hf_papers"), [tue])


def _rec(i: int) -> dict:
    return sources.record("arXiv API", f"Bench {i}", f"https://arxiv.org/abs/x{i}", "", "2026-11-20T00:00:00Z")


class DayFiles(unittest.TestCase):
    """run_days and run_window against a temporary folder and fake connectors."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.saved = (sources.RAW, sources.OUT)
        sources.RAW, sources.OUT = root / "raw", root / "out"
        self.day = dt.date(2026, 11, 20)

    def tearDown(self):
        sources.RAW, sources.OUT = self.saved
        self.tmp.cleanup()

    def urls(self, name, day):
        return [r["url"] for r in sources.read_day(name, day)]

    def test_smaller_refetch_keeps_the_file(self):
        sources.write_day("arxiv", self.day, [_rec(i) for i in range(5)])
        stat = sources.run_days("arxiv", lambda d: ([_rec(i) for i in range(3)], {}), [self.day])
        self.assertEqual(len(self.urls("arxiv", self.day)), 5)
        self.assertEqual((stat["kept_older"], stat["written"]), (1, 0))
        stat = sources.run_days("arxiv", lambda d: ([_rec(i) for i in range(6)], {}), [self.day])
        self.assertEqual(len(self.urls("arxiv", self.day)), 6)
        self.assertEqual(stat["replaced"], 1)

    def test_overlapping_search_keeps_old_ids(self):
        sources.write_day("arxiv", self.day, [_rec(1)])
        sources.run_days("arxiv", lambda d: ([_rec(2)], {}), [self.day])
        self.assertEqual(len(self.urls("arxiv",self.day)),2)

    def test_failed_day_keeps_the_file_and_goes_on(self):
        sources.write_day("arxiv", self.day, [_rec(1)])
        nxt = self.day + dt.timedelta(days=1)

        def fetch(d):
            if d == self.day:
                raise http.client.IncompleteRead(b"", 10)
            return [_rec(2)], {}
        stat = sources.run_days("arxiv", fetch, [self.day, nxt])
        self.assertEqual(self.urls("arxiv", self.day), ["https://arxiv.org/abs/x1"])
        self.assertEqual(self.urls("arxiv", nxt), ["https://arxiv.org/abs/x2"])
        self.assertEqual(stat["failed"], 1)

    def test_window_backfill_merges_into_older_day(self):
        old = sources.record("GitHub search", "a/old-bench", "https://github.com/a/old-bench", "", "2026-11-20T00:00:00Z")
        sources.write_day("github", self.day, [old])
        new = sources.record("GitHub search", "b/new-bench", "https://github.com/b/new-bench", "", "2026-11-20T09:00:00Z")
        stat = sources.run_window("github", lambda since: ([old, new], {}), dt.date(2026, 11, 6),
                                  dt.date(2026, 12, 5), backfill=True)
        self.assertEqual(self.urls("github", self.day), [old["url"], new["url"]])
        self.assertEqual(stat["written"], 1)
        # A run that finds nothing new leaves every file as it was.
        stat = sources.run_window("github", lambda since: ([old], {}), dt.date(2026, 11, 6), dt.date(2026, 12, 5), False)
        self.assertEqual(stat["written"], 0)
        self.assertFalse(sources.day_path("github", dt.date(2026, 12, 5)).exists())


class TopRow(unittest.TestCase):
    cols = {"benchmark_id": "benchmark_id", "model": "model_name", "model_id": "model_id", "score": "benchmark_score"}

    def test_highest_score_not_first_row(self):
        rows = [
            {"benchmark_id": "a", "model_name": "M1", "model_id": "m1", "benchmark_score": "50", "rank": ""},
            {"benchmark_id": "a", "model_name": "M2", "model_id": "m2", "benchmark_score": "72.5", "rank": ""},
            {"benchmark_id": "a", "model_name": "M2", "model_id": "m2", "benchmark_score": "60", "rank": ""},
            {"benchmark_id": "a", "model_name": "M3", "model_id": "m3", "benchmark_score": "", "rank": ""},
            {"benchmark_id": "b", "model_name": "M1", "model_id": "m1", "benchmark_score": "0.81", "rank": "1"},
        ]
        snap = {"id": "test", "source": "Example", "columns": self.cols}
        a, b = radar.board_entries(snap, [{"benchmark_id": "a"}, {"benchmark_id": "b"}], rows, {})
        self.assertEqual(a["top"]["score"], 72.5)
        self.assertEqual(a["top"]["model"], "M2")
        self.assertEqual(a["models"], 2)
        self.assertEqual([r["score"] for r in a["scores"]], [50, 72.5, 60])
        self.assertEqual(b["scores"], [b["top"]])
        self.assertIsNone(b["top"]["scale"])

    def test_lower_is_better(self):
        scores = radar.board_scores([{"score": n} for n in (0.92, 0.31)], {"direction": "lower_is_better"})
        self.assertEqual(scores["top"]["score"], 0.31)

    def test_board_entry(self):
        snap = {"id": "x_2026-08-17", "source": "LLM Stats", "crawled_at": "2026-08-17T18:49:35+00:00",
                "columns": {**self.cols, "organization": "organization_name"},
                "benchmark_columns": {"benchmark_id": "benchmark_id", "benchmark_name": "name"}}
        bench = [{"benchmark_id": "simplevqa", "name": "SimpleVQA"}, {"benchmark_id": "none", "name": "No Scores"}]
        rows = [{"benchmark_id": "simplevqa", "model_name": "Q", "model_id": "q", "organization_name": "Org",
                 "benchmark_score": "0.817", "benchmark_max_score": "100", "self_reported": "True"}]
        out = radar.board_entries(snap, bench, rows, {})
        self.assertEqual(out[0]["top"], {"model": "Q", "model_id": "q", "org": "Org", "score": 0.817, "scale": 100,
                                         "unit": None, "direction": None,
                                         "date": None, "self_reported": True})
        self.assertEqual(out[0]["url"], "https://llm-stats.com/benchmarks/simplevqa")
        self.assertEqual((out[1]["models"], out[1]["top"]), (0, None))
        self.assertEqual(out[1]["scores"], [])

    def test_board_preserves_protocol_and_evidence_by_row(self):
        snap = {"id": "test", "source": "Example", "columns": {"agent": "runner", "score": "points"},
                "benchmark_columns": {"metric": "outcome"}}
        bench = [{"benchmark_id": "a", "outcome": "Solved", "unit": "percent", "version": "v2", "primary": "True"}]
        rows = [{"benchmark_id": "a", "model": "M", "points": 97, "runner": "specialized"},
                {"benchmark_id": "a", "model": "M", "points": 71, "runner": "general",
                 "protocol": "single pass", "source_url": "https://example.org/run", "quote": "71% solved",
                 "primary": "false", "scope": "subset", "setting": "standard_agent", "denominator": "100",
                 "score_date": "2026-08-10T23:00:00Z"}]
        entry, = radar.board_entries(snap, bench, rows, {})
        result = entry["scores"][1]
        self.assertEqual((result["metric"], result["unit"], result["version"]), ("Solved", "percent", "v2"))
        self.assertEqual((result["agent"], result["protocol"]), ("general", "single pass"))
        self.assertIs(entry["top"]["primary"], True)
        self.assertIs(result["primary"], False)
        self.assertIs(type(result["denominator"]), int)
        self.assertEqual((result["scope"], result["setting"], result["denominator"]), ("subset", "standard_agent", 100))
        self.assertEqual((result["url"], result["date"], result["quote"]),
                         ("https://example.org/run", "2026-08-10", "71% solved"))

    def test_shared_board_evidence_keeps_run_settings(self):
        snap = {"id": "demo", "source": "Example"}
        meta = dict(benchmark_id="a", description="Coding", methodology="Single pass",
                    metric_description="Percent solved", evaluation_protocol="Full set", scale=100)
        runs = [dict(benchmark_id="a", model_name="M", benchmark_score=83, attempts=1, tools="none")]
        entry, = radar.board_entries(snap, [meta], runs, {})
        self.assertEqual(entry["description"], "Coding")
        self.assertIn("Full set", entry["context"])
        self.assertIn("Percent solved", entry["context"])
        self.assertEqual((entry["top"]["scale"], entry["top"]["attempts"], entry["top"]["tools"]), (100, 1, "none"))

    def test_sparse_board_page_shared_and_cached(self):
        url = "https://artificialanalysis.ai/evaluations/example"
        board = dict(source="Artificial Analysis", url=url, description="Coding", scores=[{}, {}])
        html = ("<script>score 99</script><div><button aria-pressed='true'>Full</button></div>"
                "<p>Accuracy counts tasks solved in one attempt.</p>"
                "<table><tr><td>A score from an unrelated model on a different task</td></tr></table>")
        entries = [dict(board), dict(board), dict(board, url=url + "-empty", scores=[]),
                   dict(board, url=url + "-complete", scores=[dict(protocol="single pass")]),
                   dict(board, url="https://example.org/unrelated")]
        with tempfile.TemporaryDirectory() as tmp, patch.object(radar, "RADAR", Path(tmp)), \
                patch.object(radar.common, "fetch_text", return_value=html) as fetch:
            radar.add_board_context(entries)
            radar.add_board_context([dict(board)])
        fetch.assert_called_once()
        self.assertEqual(entries[0]["context"], "Coding\n[selected] Full\nAccuracy counts tasks solved in one attempt.")
        self.assertEqual(entries[1]["context_url"], url)
        self.assertTrue(all("context" not in b for b in entries[2:]))

    def test_method_fetch_does_not_depend_on_summary_length(self):
        base = "https://llm-stats.com/benchmarks/"
        boards = [dict(source="LLM Stats", url=base + name, description="Topic " * 50, scores=[{}])
                  for name in ("one", "two")]
        page = "<p>The average percentage of questions answered correctly.</p>"
        with tempfile.TemporaryDirectory() as tmp, patch.object(radar, "RADAR", Path(tmp)), \
                patch.object(radar.common, "fetch_text", return_value=page) as fetch:
            radar.add_board_context([dict(b) for b in boards], limit=1)
            radar.add_board_context(boards, limit=1)
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(all("answered correctly" in board["context"] for board in boards))

    def test_run_details_and_model_release_do_not_replace_each_other(self):
        a, b = radar.board_scores([
            dict(model="M", model_release_date="2025-02-14", started_at="2026-03-04T08:00:00Z",
                 source_link="https://example.org/edition", shots=0, notes="No tools", score=0.3),
            dict(model="N", run_date="2026-02-01", source="Official report", score=0.9)
        ], {})["scores"]
        self.assertEqual((a["date"], a["model_released"], a["shots"], a["notes"]),
                         ("2026-03-04", "2025-02-14", 0, "No tools"))
        self.assertEqual((a["run_source"], b["run_source"], b["date"]),
                         ("https://example.org/edition", "Official report", "2026-02-01"))

    def test_epoch_preserves_scores_and_separates_release_date(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("benchmark_metadata.csv", "benchmark,source_file,score_column\nExample,runs.csv,Elo\n")
            z.writestr("runs.csv", "Name,Elo,Release date,Score date,Protocol\n"
                       "A,1200,2025-05-06,,custom\nB,900,2024-01-01,2025-03-03,default\nC,,,,\n")
        entry, = radar.epoch_entries(archive.getvalue())
        top, second = entry["scores"]
        self.assertEqual((entry["models"], entry["top"]["score"]), (2, 1200))
        self.assertEqual((top["model_released"], top["date"], top["scale"]), ("2025-05-06", None, None))
        self.assertEqual((second["date"], second["metric"], second["protocol"]), ("2025-03-03", "Elo", "default"))

    def test_model_card_preserves_version_and_quote(self):
        cards = "benchmarks:\n  - id: a\nmodel_cards:\n  - id: c\n    url: https://example.org/card\n"
        scores = """\
benchmarks:
  - benchmark_id: a
    metric: solved
    unit: percent
results:
  - benchmark_id: a
    source_id: c
    reported_at: 2026-01-01
    score_date: 2025-12-10
    value: 74
    version: v2
    instrument: v2-full
    protocol: default
    agent: Example
    quote: 74% solved
"""
        row, = radar.build_model_cards(cards, scores)["benchmarks"][0]["scores"]
        self.assertEqual((row["score"], row["metric"], row["unit"]), (74, "solved", "percent"))
        self.assertEqual((row["source_id"], row["reported_at"], row["date"]), ("c", "2026-01-01", "2025-12-10"))
        self.assertEqual((row["version"], row["instrument"], row["protocol"]), ("v2", "v2-full", "default"))
        self.assertEqual((row["agent"], row["quote"], row["url"]), ("Example", "74% solved", "https://example.org/card"))

    def test_external_refresh_writes_only_to_requested_state(self):
        cards = "benchmarks:\n  - id: a\n    name: Demo\n"
        board = dict(name="Demo", source="Example", scores=[])
        def source(name, age):
            return (cards if name == "model_cards.yml" else "schema_version: 1"), "cached"

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(radar, "load_yml", source), \
                patch.object(radar, "collect_boards", return_value=([], [board], {"failed": []})), \
                patch.object(radar.common, "write_json") as write:
            self.assertEqual(radar.main(["--state-dir", tmp, "--no-snapshots", "--no-epoch"]), 0)
            self.assertEqual([call.args[0] for call in write.call_args_list],
                             [Path(tmp) / "leaderboards.json", Path(tmp) / "model_cards.json"])


class Feeds(unittest.TestCase):
    def test_atom_alternate_link(self):
        body = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A new benchmark</title>
<link rel="replies" href="https://x/comments"/><link rel="alternate" href="https://x/post"/>
<updated>2026-12-01T10:00:00Z</updated></entry></feed>"""
        self.assertEqual(sources.parse_feed(body), [{"title": "A new benchmark", "link": "https://x/post",
                                                     "summary": "", "day": "2026-12-01"}])

    def test_rss_date(self):
        body = b"<rss><channel><item><title>t</title><link>https://y</link>" \
               b"<pubDate>Tue, 02 Dec 2026 08:00:00 GMT</pubDate></item></channel></rss>"
        self.assertEqual(sources.parse_feed(body)[0]["day"], "2026-12-02")


if __name__ == "__main__":
    unittest.main()
