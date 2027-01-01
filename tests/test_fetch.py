import datetime as dt
import gzip
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common
from bp.collect import announcements, reports
from bp.judge import release


class Fetch(unittest.TestCase):
    def test_feed_with_and_without_gzip_and_truncated_response(self):
        url = "https://example.org/news"
        feed = b"<rss><item><title>Meet A</title><link>https://example.org/a</link></item></rss>"
        compressed = gzip.compress(feed)
        with patch("urllib.request.urlopen", side_effect=map(io.BytesIO, [feed, compressed, compressed[:-2]])):
            for _ in range(2):
                links = list(announcements.news(url, common.fetch(url)))
                self.assertEqual(links, [("https://example.org/a", "Meet A", None)])
            with self.assertRaises(common.FetchError):
                common.fetch(url, tries=1)

    def test_report_cache_and_digest_use_decoded_body_and_respect_backoff(self):
        today = dt.date(2026, 12, 23)
        url, html = "https://example.org/report", b"<table>Results</table>"
        record = dict(card={"url": url}, sha256=hashlib.sha256(html).hexdigest(), retry="2027-01-01")
        with tempfile.TemporaryDirectory() as folder, patch.object(common, "RAW", Path(folder)):
            with patch("urllib.request.urlopen", return_value=io.BytesIO(gzip.compress(html))):
                self.assertEqual(reports.read(url, offline=False), html)
            self.assertEqual(reports.read(url, offline=True), html)
            self.assertFalse(reports.due(record, today))
            with patch.object(reports, "MAX_BYTES", 100), \
                    patch("urllib.request.urlopen", return_value=io.BytesIO(gzip.compress(b"x" * 101))):
                with self.assertRaises(OSError):
                    reports.read(url, offline=False)
            self.assertFalse(reports.due(record, today))
            for body in (gzip.compress(b"old"), b"damaged", gzip.compress(html)[:10] + b"\x07"):
                reports.cache_path(url).write_bytes(body)
                self.assertTrue(reports.due(record, today))
                self.assertFalse(reports.due(dict(record, last_error="timeout"), today))
            with self.assertRaises(OSError):
                reports.read(url, offline=True)
            with patch("urllib.request.urlopen", return_value=io.BytesIO(html)) as fetch:
                with self.assertRaises(OSError):
                    release.read_source(record, allow_download=False)
                fetch.assert_not_called()
                self.assertEqual(release.read_source(record, allow_download=True), html)
                fetch.assert_called_once()
