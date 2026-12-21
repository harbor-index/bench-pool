import datetime as dt
import hashlib
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import call, patch, Mock
from bp import common
from bp.judge import release as R
from bp.judge import release_material as M

CARD = {"model": "Delta 2.0", "url": "https://example.org/report", "published": "2026-03-04"}
LABELS = {"sample": ["SampleBench"]}


class ReleaseRequests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", BP_USAGE_FILE=""))
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.state / "release_readings.jsonl"
        self.args = ["--state-dir", str(self.state), "--apply", "--offline", "--ids", "abc"]
        raw = b"<p>Delta 2.0 achieved SampleBench-AA (1234 Elo)</p>"
        report = dict(id="abc", card=CARD, sha256=hashlib.sha256(raw).hexdigest(), status="html")
        common.write_jsonl(self.state / "release_reports.jsonl", [report])
        entry = dict(radar_id="sample", name="SampleBench", cards=[CARD])
        common.write_json(self.state / "model_cards.json", dict(benchmarks=[entry]))
        self.enterContext(patch.object(R.reports, "read", return_value=raw))
        self.enterContext(patch.object(R.api, "configured", return_value=("https://example.org", "test", "reader")))
        self.send = self.enterContext(patch("urllib.request.urlopen"))
        self.sleep = self.enterContext(patch("time.sleep"))
        self.warn = self.enterContext(patch.object(common, "warn"))

    def reply(self, text, finish="stop"):
        data = {"choices": [{"message": {"content": text}, "finish_reason": finish}]}
        return io.BytesIO(json.dumps(data).encode())

    def test_retry_then_reuse_success(self):
        self.send.side_effect = [TimeoutError(), self.reply("private output", "length"), self.reply('{"results":[]}')]
        self.assertEqual(R.main(self.args), 0)
        self.assertEqual(R.main(self.args), 0)
        self.assertEqual([c.kwargs["timeout"] for c in self.send.call_args_list], [240] * 3)
        self.assertEqual(self.sleep.call_args_list, [call(10), call(30)])
        warnings = str(self.warn.call_args_list)
        self.assertIn("abc Delta 2.0 attempt 1", warnings)
        self.assertIn("TimeoutError", warnings)
        self.assertIn("finish_reason=length", warnings)
        self.assertNotIn("private output", warnings)
        self.assertEqual(common.read_jsonl(self.path)[0]["notes"], [])

    def test_exhausted_report_is_retried_on_resume(self):
        self.send.side_effect = [self.reply(""), self.reply("{"), self.reply('{"results":null}')]
        self.assertEqual(R.main(self.args), 1)
        row, = common.read_jsonl(self.path)
        self.assertEqual(row["status"], "failed")
        self.assertIn("attempt 3", row["notes"][0])
        self.assertIn("not a list", row["notes"][0])
        self.send.side_effect = [self.reply('{"results":[]}')]
        self.assertEqual(R.main(self.args), 0)
        self.assertNotIn("status", common.read_jsonl(self.path)[0])

    def test_http_failures(self):
        for status, code, attempts in [(408, 1, 3), (429, 1, 3), (503, 1, 3), (400, 1, 1), (401, 3, 1)]:
            with self.subTest(status=status):
                self.send.reset_mock()
                self.send.side_effect = urllib.error.HTTPError(CARD["url"], status, "", {}, io.BytesIO(b"private"))
                self.assertEqual(R.main(self.args), code)
                self.assertEqual(self.send.call_count, attempts)
                self.assertIn(f"HTTP {status}", self.warn.call_args.args[0])
                self.assertNotIn("private", self.warn.call_args.args[0])


def check(text, quote, block="block-2", **kw):
    obj = dict(
        radar_id="sample", model=CARD["model"], label="SampleBench-AA", value="1234", block=block, quote=quote
    )
    return R.supported({**obj, **kw}, {block: {"text": text}}, CARD, LABELS)


class Evidence(unittest.TestCase):
    def test_exact_quote_and_version(self):
        quote = "SampleBench-AA (1234 Elo)"
        text = "Delta 2.0 achieved " + quote
        self.assertTrue(check(text, quote))
        for change in (
            dict(value="234"),
            dict(value="1234%"),
            dict(label="SampleBench"),
            dict(model="Delta 2.0 mini"),
            dict(radar_id="other"),
        ):
            self.assertIsNone(check(text, quote, **change))
        self.assertIsNone(check(text, quote + "!"))
        self.assertIsNone(check(quote, quote))

    def test_preserve_layout(self):
        row = "SampleBench-AA      1234          1255"
        page = "Metric              Delta         Delta\n                    2.0           1.0\n" + row
        self.assertTrue(check(page, row, "page-5"))
        self.assertIsNone(check(page, row, "page-5", value="1255"))

    def test_split_model_columns(self):
        lines = ["      Delta 2.0    Delta 2.0", "Metric", "         Pro         Lite"]
        self.assertTrue(R.aligned_header(lines, 8, 4, "Delta 2.0 Pro"))
        self.assertFalse(R.aligned_header(lines, 20, 4, "Delta 2.0 Pro"))
        self.assertTrue(R.reports.own_header("Delta 2.0 Lite", "Delta 2.0 (Pro / Lite / Mini)"))
        self.assertFalse(R.reports.own_header("Lite", "Delta 2.0 (Pro / Lite / Mini)"))

    def test_score_before_label(self):
        text = "Delta 2.0 also scores 1234 on SampleBench-AA"
        self.assertTrue(check(text, text))
        comparison = "Delta 2.0 beats Delta 1.0 which scores 1234 on SampleBench-AA"
        self.assertIsNone(check(comparison, comparison))

    def test_chart_coordinates(self):
        text = M.chart_lines(
            [
                (0.5, 0.95, "SampleBench-AA"),
                (0.7, 0.82, "1266"),
                (0.3, 0.81, "1234"),
                (0.3, 0.1, "Delta 2.0"),
                (0.7, 0.1, "Delta 1.0"),
            ]
        )
        self.assertTrue(check(text, M.clean(text), "chart-1"))
        self.assertIsNone(check(text, M.clean(text), "chart-1", value="1266"))
        self.assertNotIn("Aligned column", M.chart_lines([(0.5, 0.9, "1266"), (0.4, 0.1, "Delta 1.0")]))

    def test_html_script_and_host_filter(self):
        raw = b"<script>SampleBench-AA (9999)</script><p>Delta 2.0 achieved SampleBench-AA (1234 Elo)</p>"
        blocks, _ = M.material(raw, {"samplebench"})
        self.assertNotIn("9999", str(blocks))
        self.assertIn("1234", str(blocks))
        self.assertIsNone(M.image_bytes("https://assets.claude.com.example.org/chart.png", False))

    def test_stale_not_published(self):
        entry = dict(radar_id="sample", name="SampleBench", cards=[CARD])
        report = dict(id="a", sha256="hash", card=CARD)
        result = dict(quote="Their evaluator reported that Delta 2.0 scored 1234", radar_id="sample")
        reading = dict(report, prompt=R.VERSION, results=[result], checked="2026-03-05", model="reader")

        def export(r):
            return list(R.review_rows([entry], [r], [reading], dt.date(2026, 3, 6)))

        self.assertEqual(export(report)[0]["attribution"], "external")
        self.assertFalse(export(dict(report, sha256="new")))
        self.assertFalse(export(dict(report, last_error="timeout")))

    def test_pdf_page_numbers(self):
        with patch.object(M.subprocess, "run") as call:
            call.side_effect = [
                Mock(stdout=b"Pages: 3"),
                Mock(stdout=b"intro\f\fDelta 2.0 achieved SampleBench-AA (1234 Elo)\f"),
            ]
            blocks, _ = M.material(b"%PDF-1.6", {"samplebench"})
        self.assertIn("page-3", blocks)

    def test_embedded_form_feed(self):
        with patch.object(M.subprocess, "run") as call:
            call.side_effect = [
                Mock(stdout=b"Pages: 2"),
                Mock(stdout=b"a\fb\fc\f"),
                Mock(stdout=b"a\fb\f"),
                Mock(stdout=b"c\f"),
            ]
            self.assertEqual(M.pdf_pages(b"%PDF-1.6"), ["a b ", "c "])

    def test_centre_aligned_short_header(self):
        self.assertTrue(R.aligned_header(["      N-3-Ultra  Other"], 9, 4, "Nemotron 3 Ultra"))
        self.assertFalse(R.aligned_header(["      N-3-Ultra  Other"], 17, 4, "Nemotron 3 Ultra"))

    def test_table_is_not_prose(self):
        blocks, _ = M.material(
            b"<table><tr><td>SampleBench-AA 1234 Delta 2.0</td></tr></table>", {"samplebench"}
        )
        self.assertFalse(blocks)

    def test_named_subject_only(self):
        text = "On SampleBench-AA, Delta 2.0 achieved 1234 points."
        self.assertTrue(check(text, text))
        wrong = "Delta 2.0 was compared. On SampleBench-AA, Delta 1.0 achieved 1234 points."
        self.assertIsNone(check(wrong, wrong))

    def test_tesseract_pairs_columns_by_position(self):
        raw = b"level\tpage\n1\t1\t0\t0\t0\t0\t0\t0\t1000\t900\t-1\t\n"
        for i, (x, y, text) in enumerate(
            [(100, 70, "1234"), (500, 110, "5678"), (100, 820, "Delta"), (500, 820, "Omega")], 1
        ):
            raw += f"5\t1\t{i}\t1\t1\t1\t{x}\t{y}\t100\t20\t96\t{text}\n".encode()
        with (
            patch.object(M.shutil, "which", return_value="tesseract"),
            patch.object(M.subprocess, "run", return_value=Mock(stdout=raw)),
        ):
            text = M.ocr(b"image")
        self.assertIn("Aligned column: Delta = 1234", text)
        self.assertNotIn("Delta = 5678", text)

    def test_reported_score_attribution(self):
        self.assertEqual(
            R.attribution(dict(quote="In AA's independent testing, model scores 55.")), "external"
        )
