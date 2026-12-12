import threading
import unittest
from unittest.mock import patch

from bp import bootstrap as boot


class Migration(unittest.TestCase):
    def test_resume_retry(self):
        target = {i: {"id": i} for i in ("a", "b")}
        rows = {"a": target["a"]}
        with patch.object(boot, "review", side_effect=[ValueError(), target["b"]]) as review:
            boot.migrate(target, rows, "v", "", lambda *_: None, 10)
            self.assertEqual(rows, target)
            self.assertEqual([c.args[0]["id"] for c in review.call_args_list], ["b", "b"])

    def test_source_missing(self):
        packet = dict(id="a", input="x", readable=True, chars={"total": 900}, read={})
        with patch.object(boot.packets, "build", return_value=packet), patch.object(boot.api, "complete") as ask:
            result = boot.review({}, None, "v", "", threading.Event())
            self.assertEqual(result["include"], "unreadable")
            ask.assert_not_called()

    def test_provider_stop(self):
        packet = dict(id="a", readable=True, text="x", chars={"page": 900})
        with patch.object(boot.packets, "build", return_value=packet), patch.object(
                boot.api, "complete", side_effect=boot.api.Unavailable()):
            rows = {}
            with self.assertRaises(RuntimeError):
                boot.migrate({"a": {"id": "a"}}, rows, "v", "", lambda *_: None, 10)
            self.assertFalse(rows)
