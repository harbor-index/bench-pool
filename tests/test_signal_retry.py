import io
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from bp import common, signals


class SignalRetry(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bench = dict(id="demo", repo="lab/demo", hf_dataset="lab/data", arxiv="2601.00001")
        self.path = self.state / "signals.jsonl"
        self.enterContext(patch.object(common, "load_env"))
        self.enterContext(patch.dict("os.environ", S2_API_KEY=""))
        self.gh = self.enterContext(patch.object(signals, "github", return_value={"stars": 4}))
        self.hf = self.enterContext(patch.object(signals, "hugging_face", return_value={"likes": 7}))

    def collect(self, day, *args):
        common.write_jsonl(self.state / "benchmarks.jsonl", [self.bench])
        signals.main(["--state-dir", str(self.state), "--today", f"2026-12-{day}", *args])
        return common.read_jsonl(self.path)[0]

    def test_rate_limit_then_retry_does_not_redate_other_numbers(self):
        old = {"date": "2026-12-01", "stars": 2, "citations": 3}
        common.write_jsonl(self.path, [dict(id="demo", history=[old], citations={"count": 3}, checked=old["date"])])
        rate_limit = urllib.error.HTTPError(signals.S2_URL, 429, "busy",
                                            {"Retry-After": "Sun, 20 Dec 2026 12:00:00 GMT"}, None)
        self.addCleanup(rate_limit.close)
        with patch("time.sleep"), patch("urllib.request.urlopen", side_effect=rate_limit):
            partial = self.collect(20)
        self.assertEqual(partial["checked"], old["date"])
        self.assertEqual(partial["citations"], {"count": 3})
        with patch("time.sleep"), patch("urllib.request.urlopen", return_value=io.BytesIO(b'[{"citationCount":6}]')):
            row = self.collect(21)
        self.gh.assert_called_once()
        self.hf.assert_called_once()
        self.assertNotIn("last_attempt", row)
        self.assertEqual(row["checked"], "2026-12-20")
        self.assertEqual(row["hf"], {"likes": 7})
        self.assertEqual(row["github"], {"stars": 4})
        self.assertEqual(row["history"], [old, {"date": "2026-12-20", "stars": 4},
                                          {"date": "2026-12-21", "citations": 6}])

    def test_retries_expire_and_do_not_cross_targets(self):
        self.bench["first_seen"] = "2026-12-19"
        with patch.object(signals, "semantic_scholar", return_value=({}, "busy")):
            self.collect(20)
            self.bench["repo"] = "lab/replacement"
            self.collect(21)
            self.gh.assert_called_with("lab/replacement")
            self.assertEqual(self.gh.call_count, 2)
            self.hf.assert_called_once()
            self.collect(23)
            self.assertEqual((self.gh.call_count, self.hf.call_count), (2, 2))
            self.collect(23, "--all")
            self.assertEqual((self.gh.call_count, self.hf.call_count), (3, 3))

    def test_retry_keeps_paper_answer_and_checks_watched_repos_daily(self):
        common.write_jsonl(self.state / "profiles.jsonl", [dict(id="demo", release={"tasks": "not_released"})])
        self.hf.side_effect = [signals.Stop("busy"), signals.Stop("busy"), {"likes": 3}]
        answers = {self.bench["arxiv"]: {"count": 8}}
        with patch.object(signals, "semantic_scholar", return_value=(answers, None)) as papers:
            self.collect(20)
            self.collect(20)
            row = self.collect(21)
            self.assertEqual(self.collect(21), row)
        papers.assert_called_once()
        self.assertEqual(self.gh.call_count, 2)
        self.assertEqual(row["citations"], {"count": 8})
        self.assertEqual(row["repo_checked"], "2026-12-21")
