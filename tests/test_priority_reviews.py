"""Offline checks for the GitHub issue review action."""
import base64
import json
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError

from scripts import priority_reviews as reviews


ISSUE = {"title": "Review benchmark priorities", "number": 42, "user": {"login": "alice", "id": 7},
         "body": "bp-000123 high -> medium (auto: high, rev: 0)\r\nbp-000222 low -> auto (auto: medium, rev: 1)"}
INDEX = [{"id": "bp-000123", "level": "high", "state": "candidate"},
         {"id": "bp-000222", "level": "low", "auto_level": "medium", "state": "candidate"}]
PREVIOUS = {"mode": "manual", "actor": "bob", "to": "low", "issue": 30}


class Reviews(unittest.TestCase):
    def test_rated_edition_can_change_independently(self):
        index = [INDEX[0], dict(id="bp-000222", state="child", parent="bp-000123", level="high")]
        text = ISSUE["body"].splitlines()[0].replace("bp-000123", "bp-000222")
        history = {}
        self.assertEqual(reviews.apply({**ISSUE, "body": text}, index, history)[0], 1)
        self.assertEqual(list(history), ["bp-000222"])
        self.assertEqual(history["bp-000222"][0]["to"], "medium")
        index[1]["level"] = None
        self.assertEqual(reviews.apply({**ISSUE, "body": text}, index, {})[0], 0)

    def test_batch_and_replay(self):
        history = {"bp-000222": [PREVIOUS]}
        with patch.object(reviews.common, "now", return_value="2026-12-12T12:00:00Z"):
            saved, _ = reviews.apply(ISSUE, INDEX, history)
        self.assertEqual(saved, 2)
        self.assertEqual(history["bp-000123"], [{
            "actor": "alice", "issue": 42, "at": "2026-12-12T12:00:00Z", "mode": "manual",
            "from": "high", "to": "medium", "automatic": "high",
        }])
        self.assertEqual(history["bp-000222"][-1]["mode"], "automatic")
        self.assertEqual(history["bp-000222"][-1]["to"], "medium")
        self.assertEqual(reviews.apply(ISSUE, INDEX, history)[0], 0)
        self.assertEqual(len(history["bp-000222"]), 2)

    def test_only_applicable_changes_are_saved(self):
        first = ISSUE["body"].splitlines()[0]
        for row in [
            first.replace("high ->", "low ->"), first.replace("auto: high", "auto: low"),
            first.replace("rev: 0", "rev: 1"), first.replace("medium", "high"),
            first.replace("medium", "invalid"), first.replace("bp-000123", "bp-000999"),
            first + " actor=someone", first + " ; exit 1", "",
        ]:
            with self.subTest(row=row):
                self.assertEqual(reviews.apply({**ISSUE, "body": row}, INDEX, {})[0], 0)
        history = {}
        saved, report = reviews.apply({**ISSUE, "body": first + "\n" + first}, INDEX, history)
        self.assertEqual(saved, 1)
        self.assertIn("duplicate", report)
        self.assertEqual(reviews.apply(ISSUE, [{**INDEX[0], "state": "excluded"}], {})[0], 0)

    @patch.object(reviews, "api")
    def test_only_repository_writers_can_change_history(self, api):
        for access in [{"permission": "read"}, {"permission": "none"}, {"permission": "admin", "user": {"id": 8}},
                       HTTPError("", 404, "Not found", {}, None)]:
            api.reset_mock()
            api.side_effect = [{"state": "open"}, access, {}, {}]
            reviews.review("org/repo", ISSUE)
            self.assertEqual(api.call_args_list[1], call("repos/org/repo/collaborators/alice/permission"))
            self.assertIn("write access", api.call_args_list[2].args[1]["body"])
            self.assertEqual(api.call_args_list[3], call("repos/org/repo/issues/42", {"state": "closed"}, method="PATCH"))

    @patch.object(reviews, "api")
    def test_retry_does_not_overwrite_simultaneous_change(self, api):
        first = {"object": {"sha": "first"}}
        second = {"object": {"sha": "second"}}
        api.side_effect = [
            {"state": "open"}, {"permission": "write", "user": ISSUE["user"]},
            first, INDEX, {"bp-000222": [PREVIOUS]}, {"errors": [{"message": "Head changed"}]},
            second, INDEX, {"bp-000222": [PREVIOUS], "bp-000123": [PREVIOUS]}, {"data": {}}, {}, {},
        ]
        reviews.review("org/repo", ISSUE)
        calls = api.call_args_list
        self.assertEqual(calls[7], call(f"repos/org/repo/contents/{reviews.INDEX}?ref=second", raw=True))
        commit = calls[9].args[1]["variables"]["input"]
        self.assertEqual(commit["expectedHeadOid"], "second")
        history = json.loads(base64.b64decode(commit["fileChanges"]["additions"][0]["contents"]))
        self.assertEqual(history["bp-000123"], [PREVIOUS])
        self.assertEqual(history["bp-000222"][-1]["actor"], "alice")
        self.assertIn("bp-000123: conflict", calls[10].args[1]["body"])
        self.assertIn("bp-000222: low → medium", calls[10].args[1]["body"])

    @patch.object(reviews, "api")
    def test_failed_commit_leaves_issue_open(self, api):
        head = {"object": {"sha": "first"}}
        api.side_effect = [
            {"state": "open"}, {"permission": "admin", "user": ISSUE["user"]},
            head, INDEX, {}, {"errors": [{"message": "Branch protected"}]}, head,
        ]
        with self.assertRaisesRegex(RuntimeError, "Branch protected"):
            reviews.review("org/repo", ISSUE)

    @patch.object(reviews, "api")
    def test_only_open_priority_issues(self, api):
        reviews.review("org/repo", {**ISSUE, "title": "Bug report"})
        api.assert_not_called()
        api.return_value = {"state": "closed"}
        reviews.review("org/repo", ISSUE)
        api.assert_called_once_with("repos/org/repo/issues/42")
