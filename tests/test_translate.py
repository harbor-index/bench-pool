import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common, daily, translate
from bp.judge import api


class Translation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.path = self.out / "zh-data.json"
        self.args = ["--out-dir", tmp.name, "--limit", "1"]

    @patch("bp.translate.api.complete")
    def test_only_missing_candidate_prose_is_translated(self, complete):
        common.write_json(self.path, {"Existing": "已有译文"})
        common.write_json(self.out / "candidates.json", [
            {"first_seen": "2026-01-01", "problem": "Older", "highlight": "Existing"},
            {"first_seen": "2026-02-01", "highlight": "Newer", "design": "Accuracy: 52%",
             "problem": "Older", "quotes": {"highlight": "Original evidence"}},
        ])
        complete.return_value = '{"0":"新内容","1":"Older","2":"准确率 25%","extra":"无关内容"}'
        self.assertEqual(translate.main(self.args), 0)
        self.assertEqual(json.loads(complete.call_args.args[1]), {"0": "Newer", "1": "Older", "2": "Accuracy: 52%"})
        self.assertEqual(common.read_json(self.path), {"Existing": "已有译文", "Newer": "新内容"})

    @patch("bp.translate.api.complete")
    def test_batch_limit_and_refusal_preserve_translations(self, complete):
        rows = [{"highlight": f"Task {n}"} for n in range(2 * translate.BATCH_SIZE + 1)]
        common.write_json(self.out / "candidates.json", rows)
        complete.return_value = json.dumps({str(n): f"任务 {n}" for n in range(translate.BATCH_SIZE)})
        self.assertEqual(translate.main(self.args), 0)
        complete.assert_called_once()
        cached = common.read_json(self.path)
        self.assertEqual(len(cached), translate.BATCH_SIZE)
        complete.side_effect = api.Refused("unavailable")
        self.assertEqual(translate.main([*self.args[:-1], "3"]), 3)
        self.assertEqual(complete.call_count, 2)
        self.assertEqual(common.read_json(self.path), cached)

    def test_daily_translation_is_opt_in(self):
        for args, expected in [([], "skip"), (["--translation-limit", "2"], "run"),
                               (["--translation-limit", "2", "--skip-model"], "skip")]:
            with self.subTest(args=args), patch("sys.stdout", new=io.StringIO()) as out:
                daily.main(["--dry-run", *args])
                self.assertIn(f"[{expected:4}] translate", out.getvalue())
