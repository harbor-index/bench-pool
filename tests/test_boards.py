import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp import common
from bp.collect import boards

DAY = dt.date(2026, 12, 23)
SLUG = "lab/example"
HUB = [{"slug": SLUG}]
PAGE = boards.HUB_PAGE + "/" + SLUG
AA_LIST = '<a href="/evaluations/example">'
AA_RESULT = "<p>Model A scores the highest on Example with a score of 84%.</p>"
HUB_LIST = "".join(f'<a href="/orgs/lab/datasets/example/latest/leaderboards/{n}"></a>' for n in ("a", "b"))
BOARD = dict(package=SLUG, name="a", title="Example", rank_by=[dict(accessor="metrics.pass")],
             columns=[dict(accessor="metrics.pass", header="Pass rate")])
ROW = dict(id="1", status="display", metadata=dict(model_display="Model A", agent_display="Agent"),
           metrics={"pass": 65})


class Boards(unittest.TestCase):
    def test_explicit_board_reference_preserves_the_board_name(self):
        self.assertEqual(boards.hub_reference(boards.hub_url(SLUG, "previous")), (SLUG, "previous"))
        self.assertIsNone(boards.hub_reference("https://example.org/datasets/lab/example?leaderboard=default"))
        self.assertIsNone(boards.hub_reference(PAGE + "/latest?tab=leaderboard"))

    def test_public_rows_accept_strings_labels_and_raw_fallbacks(self):
        meta = dict(model_display={"label": "Model A"}, agent_display={"label": "Agent"})
        raw = dict(model_display=[], model="Model A", agent_display={"label": None}, agent="Agent")
        entry = boards.hub_entry(BOARD, [None, dict(ROW, metadata=None), dict(ROW, metrics={}),
                                         dict(ROW, status="hidden"), ROW])
        self.assertEqual(entry, boards.hub_entry(BOARD, [dict(ROW, metadata=meta)]))
        self.assertEqual(entry, boards.hub_entry(BOARD, [dict(ROW, metadata=raw)]))
        score, = entry["scores"]
        self.assertEqual((score["model"], score["agent"]), ("Model A", "Agent"))

    def test_bad_package_does_not_discard_other_sources(self):
        with patch.object(common, "fetch_text", side_effect=[AA_LIST, AA_RESULT]):
            state, stats = boards.refresh({}, [None, {}], DAY)
        self.assertEqual(stats["failed"], 2)
        self.assertEqual([b["source"] for b in boards.entries(state)], ["Artificial Analysis"])

    def test_successful_catalogue_replaces_withdrawn_boards(self):
        entry = boards.hub_entry(BOARD, [ROW])
        old = dict(entry, url=boards.hub_url(SLUG, "b"))
        stale = boards.AA + "/withdrawn"
        previous = {"pages": {PAGE: {"boards": ["a", "b"]}, old["url"]: {"data": [old]},
                              boards.AA: {"data": [stale]}, stale: {"data": [{"url": stale}]}}}
        with (patch.object(common, "fetch_text", side_effect=[AA_LIST, AA_RESULT, HUB_LIST.split("</a>")[0]]),
              patch.object(boards, "hub_board", return_value=entry)):
            state, _ = boards.refresh(previous, HUB, DAY)
        self.assertEqual({board["url"] for board in boards.entries(state)}, {boards.AA + "/example", entry["url"]})

    def test_one_malformed_board_preserves_its_last_reading_and_writes_other_sources(self):
        old = boards.hub_entry(BOARD, [dict(ROW, metrics={"pass": 12})])
        previous = {"pages": {PAGE: {"success": "2026-12-22", "data": [old]}}}
        bad = {"leaderboard": None}
        good = {"leaderboard": dict(BOARD, name="b"), "rows": [ROW], "pagination": {"total_pages": 1}}
        with tempfile.TemporaryDirectory() as folder, patch.object(common, "today", return_value=DAY):
            path = Path(folder) / "boards.json"
            common.write_json(path, previous)
            common.write_json(path.parent / "harbor.json", {"hub": HUB})
            with (patch.object(common, "fetch_text", side_effect=[AA_LIST, AA_RESULT, HUB_LIST]),
                  patch.object(common, "fetch_json", side_effect=[bad, good]),
                  patch.object(common, "say") as say):
                self.assertEqual(boards.main(["--state-dir", folder]), 0)
            stats = json.loads(say.call_args.args[0].removeprefix("RESULT "))
            self.assertEqual((stats["failed"], stats["boards"]), (1, 3))
            state = common.read_json(path)
        summary = boards.summary(state)["Harbor Hub"]
        self.assertEqual((summary["oldest"], summary["latest"]), ("2026-12-22", DAY.isoformat()))
        self.assertIn(old, boards.entries(state))

        with (patch.object(common, "fetch_text") as fetch,
              patch.object(common, "fetch_json", return_value=dict(good, leaderboard=BOARD)) as api):
            fixed, stats = boards.refresh(state, HUB, DAY)
            self.assertEqual(stats["reused"], 4)
            self.assertEqual(stats["failed"], 0)
            self.assertNotIn(old, boards.entries(fixed))
            self.assertEqual(len(list(boards.entries(fixed))), 3)
            again, stats = boards.refresh(fixed, HUB, DAY)
            self.assertEqual(again, fixed)
            self.assertEqual(stats["attempted"], 0)
            fetch.assert_not_called()
            api.assert_called_once()
