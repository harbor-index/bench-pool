"""Collect stage, without the network: the YAML reader, the arXiv replace rule, the leaderboard top row.

    python3 -m unittest tests.test_collect
"""
from __future__ import annotations

import datetime as dt
import http.client
import tempfile
import unittest
from pathlib import Path

from bp.collect import radar, sources
from bp.collect.radar import YamlError, parse_yaml


class YamlReader(unittest.TestCase):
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
        tops = radar.top_rows(rows, self.cols)
        self.assertEqual(tops["a"]["score"], 72.5)
        self.assertEqual(tops["a"]["row"]["model_name"], "M2")
        self.assertEqual(tops["a"]["models"], 2)               # distinct models with a score
        self.assertEqual(tops["b"]["models"], 1)

    def test_percent_scales(self):
        self.assertEqual(radar.as_percent(0.81, 1.0), 81.0)
        self.assertEqual(radar.as_percent(0.8, 100.0), 80.0)    # LLM Stats: a fraction stored against 100
        self.assertIsNone(radar.as_percent(9.0, 100.0))        # MT-Bench: a ten-point rating
        self.assertEqual(radar.as_percent(72.7, 100.0), 72.7)
        self.assertIsNone(radar.as_percent(1769.0, 3000.0))    # Elo against a maximum
        self.assertIsNone(radar.as_percent(0.9, 1.0, metric="Elo"))
        self.assertEqual(radar.as_percent(88.0, None, unit="percent"), 88.0)
        self.assertIsNone(radar.as_percent(88.0, None))        # no maximum, no unit: not trusted
        self.assertEqual(radar.as_percent(88.0, None, percent_without_max=True), 88.0)

    def test_board_entry(self):
        snap = {"id": "x_2026-08-17", "source": "LLM Stats", "crawled_at": "2026-08-17T18:49:35+00:00",
                "columns": {**self.cols, "organization": "organization_name"},
                "benchmark_columns": {"benchmark_id": "benchmark_id", "benchmark_name": "name"}}
        bench = [{"benchmark_id": "simplevqa", "name": "SimpleVQA"}, {"benchmark_id": "none", "name": "No Scores"}]
        rows = [{"benchmark_id": "simplevqa", "model_name": "Q", "model_id": "q", "organization_name": "Org",
                 "benchmark_score": "0.817", "benchmark_max_score": "100", "self_reported": "True"}]
        out = radar.board_entries(snap, bench, rows, {})
        self.assertEqual(out[0]["top"], {"model": "Q", "org": "Org", "score": 81.7, "scale": 100,
                                         "date": "2026-08-17", "self_reported": True})
        self.assertEqual(out[0]["url"], "https://llm-stats.com/benchmarks/simplevqa")
        self.assertEqual((out[1]["models"], out[1]["top"]), (0, None))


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
