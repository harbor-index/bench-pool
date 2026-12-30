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
        self.read_source = self.enterContext(patch.object(R.reports, "read", return_value=raw))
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

    def test_old_reading_reused_and_rejections_auditable(self):
        raw = self.read_source.return_value
        sha = hashlib.sha256(raw).hexdigest()
        inputs = ["release-2", sha, CARD, LABELS, False]
        stamp = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        old = dict(id="abc", prompt="release-2", sha256=sha, input=stamp, card=CARD, results=[], rejected=2)
        common.write_jsonl(self.path, [old])
        self.assertEqual(R.main(self.args), 0)
        self.send.assert_not_called()
        self.read_source.assert_not_called()
        self.assertEqual(common.read_jsonl(self.path), [old])

        bad = candidate(value_id="n9999")
        self.send.return_value = self.reply(json.dumps({"results": [candidate(), bad]}))
        self.assertEqual(R.main([*self.args, "--refresh"]), 0)
        self.assertEqual(R.main(self.args), 0)
        self.send.assert_called_once()
        row, = common.read_jsonl(self.path)
        self.assertEqual(row["prompt"], R.VERSION)
        self.assertEqual(row["results"][0]["value"], "1234")
        self.assertEqual(row["rejected"], 1)
        failure, = row["rejections"]
        self.assertEqual(failure["candidate"], bad)
        self.assertIn("unknown value_id", failure["reason"])
        self.assertIn("1234", failure["quote"])

    def test_multi_model_tables_are_not_truncated(self):
        rows = [candidate(label=f"Task {i}", model=f"Model {j}") for i in range(8) for j in range(2)]
        self.assertEqual(R.parse_results(json.dumps({"results": rows})), rows)
        self.assertIn("release-3", R.READABLE)

    def test_failed_refresh_preserves_a_good_reading(self):
        self.send.return_value = self.reply(json.dumps({"results": [candidate()]}))
        self.assertEqual(R.main(self.args), 0)
        saved = self.path.read_bytes()
        self.send.side_effect = TimeoutError()
        self.assertEqual(R.main([*self.args, "--refresh", "--charts"]), 1)
        self.assertEqual(self.path.read_bytes(), saved)
        self.send.side_effect = [self.reply(json.dumps({"results": [row]}))
                                 for row in ({}, {"status": "reported"}, candidate(evidence=[]))]
        self.assertEqual(R.main([*self.args, "--refresh", "--backfill"]), 1)
        self.assertEqual(self.path.read_bytes(), saved)

    def test_backfill_updates_empty_reports_once_and_keeps_existing_scores(self):
        report, = common.read_jsonl(self.state / "release_reports.jsonl")
        old = dict(report, prompt="release-2", results=[], status="no_material")
        common.write_jsonl(self.path, [old])
        args = [*self.args, "--backfill"]
        with patch.object(R, "material", return_value=({}, [])) as material:
            self.assertEqual(R.main(args), 0)
            current, = common.read_jsonl(self.path)
            self.assertEqual((current["prompt"], current["status"]), (R.VERSION, "no_material"))
            self.assertEqual(R.main(args), 0)
            material.assert_called_once()
            scored = dict(report, prompt="release-2", results=[candidate()])
            common.write_jsonl(self.path, [scored])
            self.assertEqual(R.main(args), 1)
            self.assertEqual(common.read_jsonl(self.path), [scored])
        self.send.assert_not_called()

    def test_backfill_keeps_completed_reports_with_old_chart_warnings(self):
        self.send.return_value = self.reply('{"results":[]}')
        self.assertEqual(R.main(self.args), 0)
        row, = common.read_jsonl(self.path)
        row.update(checked="2020-01-01", notes=["chart-1 unavailable"])
        common.write_jsonl(self.path, [row])
        self.assertEqual(R.main([*self.args, "--backfill"]), 0)
        self.send.assert_called_once()
        self.assertEqual(common.read_jsonl(self.path), [row])
        self.send.return_value = self.reply('{"results":[]}')
        self.assertEqual(R.main(self.args), 0)
        self.assertEqual(self.send.call_count, 2)

    def test_upgrade_includes_no_material_and_resumes_after_a_failure(self):
        report, = common.read_jsonl(self.state / "release_reports.jsonl")
        reports = [dict(report, id=i) for i in ("a", "b", "c", "d", "new")]
        common.write_jsonl(self.state / "release_reports.jsonl", reports)
        old = [dict(r, prompt="release-2", results=[], status="no_material") for r in reports[:-1]]
        common.write_jsonl(self.path, old)
        args = ["--state-dir", str(self.state), "--offline", "--upgrade", "--apply"]
        self.send.side_effect = [self.reply('{"results":[]}') for _ in range(3)] + [TimeoutError()] * 3
        self.assertEqual(R.main(args), 1)
        self.assertEqual(common.read_jsonl(self.path)[-1], old[-1])
        self.send.side_effect = [self.reply(json.dumps({"results": [candidate()]}))]
        self.assertEqual(R.main(args), 0)
        self.assertEqual(R.main(args), 0)
        self.assertEqual(self.send.call_count, 7)
        rows = common.read_jsonl(self.path)
        self.assertEqual([r["prompt"] for r in rows], [R.VERSION] * 4)
        self.assertEqual(rows[-1]["results"][0]["value"], "1234")

    def test_upgrade_checks_a_missing_download_before_asking_the_model(self):
        report, = common.read_jsonl(self.state / "release_reports.jsonl")
        common.write_jsonl(self.path, [dict(report, prompt="release-2", results=[])])
        original = self.path.read_bytes()
        self.read_source.return_value = b"new edition"
        with patch.object(R.reports, "cache_path", return_value=self.state / "missing.gz"):
            self.assertEqual(R.main(["--state-dir", str(self.state), "--apply", "--upgrade"]), 1)
        self.read_source.assert_called_once_with(CARD["url"], offline=False)
        self.send.assert_not_called()
        self.assertEqual(self.path.read_bytes(), original)

    def test_upgrade_recovers_stale_source_and_keeps_scores_if_text_is_missing(self):
        report, = common.read_jsonl(self.state / "release_reports.jsonl")
        old = dict(report, prompt="release-2", results=[candidate()])
        common.write_jsonl(self.path, [old])
        self.read_source.side_effect = [b"old edition", self.read_source.return_value]
        with patch.object(R.reports, "cache_path", return_value=self.path), \
                patch.object(R, "material", return_value=({}, [])) as material:
            self.assertEqual(R.main(["--state-dir", str(self.state), "--apply", "--upgrade"]), 1)
        self.assertEqual(self.read_source.call_args_list,
                         [call(CARD["url"], offline=True), call(CARD["url"], offline=False)])
        material.assert_called_once()
        self.send.assert_not_called()
        self.assertEqual(common.read_jsonl(self.path), [old])

    def test_backfill_retains_budget_and_distinguishes_rejection_from_failure(self):
        self.send.side_effect = [TimeoutError(), self.reply('{"results":[]}', "length"),
                                 self.reply(json.dumps({"results": [candidate(status="uncertain")]}))]
        with patch.dict("os.environ", OPENAI_MAX_TOKENS="500"):
            self.assertEqual(R.main([*self.args, "--backfill"]), 0)
        self.assertEqual([json.loads(c.args[0].data)["max_tokens"] for c in self.send.call_args_list],
                         [500, 500, 1000])
        row, = common.read_jsonl(self.path)
        self.assertEqual(row["rejections"][0]["reason"], "uncertain")
        self.assertEqual(row["results"], [])

    def test_context_across_paragraphs(self):
        raw = b"<p>Delta 2.0</p><p>SampleBench-AA</p><p>It achieves 63.7%.</p><p>Only 49 tasks ran.</p>"
        self.read_source.return_value = raw
        path = self.state / "release_reports.jsonl"
        report, = common.read_jsonl(path)
        common.write_jsonl(path, [dict(report, sha256=hashlib.sha256(raw).hexdigest())])
        refs = ["block-1", "block-2", "block-3", "block-4"]
        answer = candidate(value_id="n2", evidence=refs, reason="The reported rate covers a subset.")
        self.send.return_value = self.reply(json.dumps({"results": [answer]}))
        self.assertEqual(R.main(self.args), 0)
        request = json.loads(self.send.call_args.args[0].data)
        self.assertEqual(list(json.loads(request["messages"][1]["content"])["sources"]), refs)
        item, = common.read_jsonl(self.path)[0]["results"]
        self.assertEqual(item["block"], "block-3")
        self.assertEqual(item["quote"], "Delta 2.0\nSampleBench-AA\nIt achieves 63.7%.\nOnly 49 tasks ran.")


def candidate(**fields):
    return {**dict(status="reported", model=CARD["model"], radar_id="sample", label="SampleBench-AA",
                   evidence=["block-1"], value_id="n2", reason="The table names the released model."), **fields}


def resolve(inputs, blocks):
    lines, values = R.source_lines(blocks), {}
    R.records.mark_numbers(lines, values)
    return R.resolve_results(inputs, lines, blocks, CARD, LABELS, values)


class Evidence(unittest.TestCase):
    def test_numbers_preserve_sign_and_exclude_layout_attributes(self):
        blocks = {"block-1": {"text": "<td colspan=2> −11.8 % </td>"}}
        inputs = [candidate(value_id=n) for n in ("n2", "11.8%", "n1")]
        rows, rejected = resolve(inputs, blocks)
        self.assertEqual([row["value"] for row in rows], ["-11.8%"])
        self.assertEqual(len(rejected), 2)
        self.assertEqual(rows[0]["quote"], blocks["block-1"]["text"])

    def test_source_references_and_reader_decisions(self):
        blocks = {"block-1": {"text": "Delta 2.0 scored 1,234 points. The threshold was 95%."},
                  "block-2": {"text": "Another model scored 9999."}}
        inputs = [candidate(), candidate(), candidate(value_id="234"), candidate(value_id="1234%"),
                  candidate(value_id="n9999"), candidate(evidence=["block-3"]), candidate(radar_id="other"),
                  candidate(model="Delta 2.0 mini"), candidate(value_id="n3", status="not_result"),
                  candidate(status="uncertain", reason="Cannot identify the system.")]
        accepted, rejected = resolve(inputs, blocks)
        self.assertEqual([row["value"] for row in accepted], ["1234"])
        self.assertEqual(len(rejected), len(inputs) - 1)
        self.assertEqual(rejected[-1]["candidate"]["reason"], "Cannot identify the system.")
        self.assertEqual(rejected[-2]["reason"], "not_result")

    def test_separate_headers_row_and_footnote(self):
        blocks = {"page-5": {"text": "Metric   Delta 2.0   Delta 1.0\nSampleBench-AA\n         12.3%       4.5%"},
                  "page-6": {"text": "Single attempt per task."}}
        refs = ["page-5:1", "page-5:2", "page-5:3", "page-6"]
        answer = candidate(value_id="n3", evidence=refs, quote="Never trust generated quotations")
        rows, rejected = resolve([answer], blocks)
        self.assertEqual(rejected, [])
        self.assertEqual(rows[0]["quote"], blocks["page-5"]["text"] + "\nSingle attempt per task.")
        self.assertEqual(rows[0]["evidence"], refs)

    def test_chart_caption_and_explicit_vision(self):
        html = b'<img alt="Performance chart" src="https://storage.googleapis.com/c.png">'
        caption = "SampleBench-AA\nDelta 2.0 achieves 62.3% on the full set."
        with patch.object(M, "image_bytes", return_value=b"\x89PNG\r\n\x1a\n"), \
                patch.object(M, "ocr", return_value=caption):
            for vision in (False, True):
                blocks, _ = M.material(html, {"samplebench"}, charts=True, vision=vision)
                lines = R.source_lines(blocks)
                content = R.request_content(CARD, LABELS, blocks, lines)
                if vision:
                    self.assertTrue(content[-1]["image_url"]["url"].startswith("data:image/png;base64,"))
                else:
                    self.assertIsInstance(content, str)
                answer = candidate(evidence=["chart-1:1", "chart-1:2"], value_id="n2")
                rows, _ = resolve([answer], blocks)
                self.assertEqual(rows[0]["quote"], caption)
                self.assertIn("asset_sha256", rows[0])

    def test_long_tables_keep_their_model_columns(self):
        body = "".join(f"<tr><th>SampleBench {i}</th><td>71% $4.20</td></tr>" for i in range(60))
        html = "".join(f"<table><tr><td></td><th>{name}</th></tr>{body}</table>" for name in ("A", "B"))
        blocks, _ = M.material(html.encode(), {"SampleBench"})
        self.assertEqual([b["text"] for b in blocks.values() if "SampleBench" not in b["text"]],
                         ["<td> </td> <th> A </th>", "<td> </td> <th> B </th>"])

    def test_html_table_preserves_headers_and_spans(self):
        html = b"""<table><caption>One attempt</caption><tr><th colspan="2">Models</th></tr>
                   <tr><th>Delta 2.0</th><th>Delta 1.0</th></tr>
                   <tr><td>1234</td><td></td></tr></table>"""
        blocks, _ = M.material(html, {"samplebench"})
        self.assertIn("One attempt", blocks["block-1"]["text"])
        self.assertIn("colspan=2", blocks["block-2"]["text"])
        self.assertIn("Delta 2.0", blocks["block-3"]["text"])
        self.assertIn("<td> </td>", blocks["block-4"]["text"])

    def test_html_script_and_host_filter(self):
        raw = b"<script>SampleBench-AA (9999)</script><p>Delta 2.0 achieved SampleBench-AA (1234 Elo)</p>"
        blocks, _ = M.material(raw, {"samplebench"})
        self.assertNotIn("9999", str(blocks))
        self.assertIn("1234", str(blocks))
        self.assertIsNone(M.image_bytes("https://assets.claude.com.example.org/chart.png", False))

    def test_stale_not_published(self):
        entry = dict(radar_id="sample", name="SampleBench", cards=[CARD])
        report = dict(id="a", sha256="hash", card=CARD)
        result = dict(attribution="external", quote="Their evaluator reported that Delta 2.0 scored 1234", radar_id="sample")
        reading = dict(report, prompt="release-2", results=[result], checked="2026-03-05", model="reader")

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
