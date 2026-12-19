"""Check model columns, cached report evidence and historical coverage."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from bp.collect import reports as R

CARD = {
    "model": "Demo-5.4 / Demo-5.4 Pro",
    "vendor": "Lab",
    "url": "https://example.org/a",
    "published": "2026-03-05",
}
NAMES = {"gdpval": "gdpval", "mathvista": "mathvista", "τ3bench": "tau3"}


def cells(rows):
    return R.extract(
        (
            "<table><tr><th>Evaluation</th><th>Demo-5.4 mini</th><th>Demo‑5.4 (xhigh)</th></tr>"
            + rows
            + "</table>"
        ).encode(),
        CARD,
        NAMES,
    )[1]


class Reports(unittest.TestCase):
    def test_cold_cache_honors_request_backoff(self):
        day = R.dt.date(2026, 12, 12)
        record = {"retry": "2026-12-30", "card": CARD}
        with patch.object(R, "cache_path") as path:
            path.return_value.is_file.return_value = False
            self.assertTrue(R.due(record, day))
            self.assertFalse(R.due(dict(record, last_error="timeout"), day))
            path.return_value.is_file.return_value = True
            self.assertFalse(R.due(record, day))

    def test_only_model_column_with_raw_label(self):
        rows = cells("<tr><td>GDPval-AA v2</td><td>1200</td><td>1686</td></tr>")
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            (rows[0]["column"], rows[0]["value"], rows[0]["label"], rows[0]["qualified"]),
            (3, "1686", "GDPval-AA v2", True),
        )

    def test_carry_the_table_protocol_and_metric(self):
        html = b"""<table><caption>Full set, single attempt</caption>
            <tr><th>Tasks solved (%)</th><th>Demo-5.4</th></tr>
            <tr><td>GDPval</td><td>83</td></tr></table>"""
        row, = R.extract(html, CARD, NAMES)[1]
        self.assertEqual(row["context"], "Full set, single attempt Tasks solved (%)")

    def test_reparse_old_table_without_redating_or_losing_history(self):
        html = b"""<table><caption>One attempt</caption><tr><th>Accuracy</th><th>Demo-5.4</th></tr>
                       <tr><td>GDPval</td><td>83</td></tr></table>"""
        card = dict(CARD, published="2024-04-01")
        rid = hashlib.sha256((card["url"] + "\n" + card["model"]).encode()).hexdigest()
        report = dict(id=rid, card=card, status="table", checked="2026-12-01", retry="2026-12-31",
                      sha256=hashlib.sha256(html).hexdigest(), cells=[dict(radar_id="gdpval", value="83")])
        with tempfile.TemporaryDirectory() as tmp, patch.object(R.common, "RAW", Path(tmp)), \
                patch.object(R.common, "today", return_value=R.dt.date(2026, 12, 12)), \
                patch.object(R.urllib.request, "urlopen", side_effect=AssertionError("unexpected download")):
            path = Path(tmp) / "release_reports.jsonl"
            R.common.write_jsonl(path, [report])
            R.common.write_json(Path(tmp) / "model_cards.json", {
                "benchmarks": [dict(name="GDPval", radar_id="gdpval", cards=[card])]})
            cached = R.cache_path(card["url"])
            cached.parent.mkdir()
            cached.write_bytes(R.gzip.compress(html))
            self.assertEqual(R.main(["--state-dir", tmp]), 0)
            current, = R.common.read_jsonl(path)
            self.assertEqual(current["checked"], report["checked"])
            self.assertEqual(current["cells"][0]["context"], "One attempt Accuracy")
            cached.unlink()
            self.assertEqual(R.main(["--state-dir", tmp, "--offline"]), 1)
            self.assertEqual(R.common.read_jsonl(path), [current])

    def test_footnotes_and_missing_models_not_inferred(self):
        for v in ("-", "83.2*", "reported 90", ""):
            self.assertFalse(cells(f"<tr><td>GDPval</td><td>90%</td><td>{v}</td></tr>"))
        self.assertFalse(R.own_header("Demo-5.4 Pro", "Demo-5.4"))
        self.assertFalse(R.own_header("Demo-54", "Demo-5.4"))
        self.assertTrue(R.own_header("Qwen3.8-Max", "Qwen3.8-Max"))

    def test_skip_spans_without_losing_other_sections(self):
        rows = cells(
            '<tr><td colspan="3">Vision</td></tr><tr><td>MathVista (mini)</td><td>95</td><td>83</td></tr>'
            '<tr><td>GDPval</td><td rowspan="2">70</td><td>80</td></tr>'
            "<tr><td>GDPval</td><td>50</td><td>90</td></tr>"
        )
        self.assertEqual([(r["row"], r["label"]) for r in rows], [(3, "MathVista (mini)")])

    def test_unicode_versions_and_unsupported_documents(self):
        self.assertFalse(cells("<tr><td>τ²-Bench</td><td>10</td><td>20</td></tr>"))
        self.assertEqual(R.extract(b"%PDF-1.6", CARD, NAMES), ("pdf", []))
        self.assertEqual(R.extract(b"Demo 5.4 GDPval 90%", CARD, NAMES)[1], [])

    def test_unlisted_pair_and_stale_record(self):
        entries = [
            {"name": "Other", "radar_id": "other", "cards": [CARD]},
            {"name": "GDPval", "radar_id": "gdpval", "cards": []},
        ]
        row = {
            "card": CARD,
            "cells": [{"radar_id": "gdpval"}],
            "checked": "2026-04-01",
            "last_error": "Timeout",
        }
        lead = list(R.review_rows(entries, [row]))[0]
        self.assertFalse(lead["listed"])
        self.assertTrue(lead["stale"])
        self.assertFalse(list(R.review_rows(entries, [dict(row, card=dict(CARD, vendor="Other"))])))
