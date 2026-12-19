"""Cross-check the site's counts against the records they describe."""
import datetime as dt
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from bp import common, export, priority

STATE = Path(__file__).parent / "fixtures" / "state"
TODAY = dt.date(2026, 12, 5)


class ExportCounts(unittest.TestCase):
    def setUp(self):
        self.state = priority.load(STATE)
        self.priorities = common.by_id(priority.compute(self.state, TODAY))

    def test_screen_count_excludes_historical_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            common.write_jsonl(state / "screen.jsonl", [dict(id=k) for k in ("old", "kept")])
            common.write_jsonl(state.parent / "work/candidates.jsonl", [dict(rid=k) for k in ("kept", "new")])
            out = export.build(self.state, self.priorities, TODAY, state)
            f = out["meta.json"]["funnel"]
            self.assertEqual((f["candidates"], f["screened"]), (2, 1))

    def test_possible_live_adapter_holds_suggestion_until_checked(self):
        bid = "bp-000006"
        pr = {"url": "https://github.com/harbor-index/adapters/pull/1", "unverified": True}
        self.state["harbor_status"][bid] = {"status": "none", "adapter_prs": [pr]}
        for stage in ("open", "merged", "closed"):
            pr["state"] = stage
            out = export.build(self.state, self.priorities, TODAY, STATE)
            c = common.by_id(out["candidates.json"])[bid]
            self.assertEqual(c["harbor"], "none")
            self.assertEqual(c["adapter_prs"], [pr])
            self.assertEqual(c["can_suggest"], stage == "closed")

    def test_summary_only_record_is_unreadable_even_with_a_stale_priority(self):
        self.state["profiles"]["bp-000001"]["read"] = {}
        self.state["by_id"]["bp-000001"]["area"] = None
        self.state["by_id"]["bp-000003"]["area"] = None
        out = export.build(self.state, self.priorities, TODAY, STATE)
        f = out["meta.json"]["funnel"]
        self.assertEqual(f["profiled"], 16)
        self.assertEqual((f["included"], f["waiting"], f["excluded"], f["unreadable"]), (13, 1, 1, 2))
        self.assertEqual(f["benchmarks"], f["included"] + f["waiting"] + f["excluded"] + f["unreadable"])
        self.assertEqual(len(out["index.json"]), f["benchmarks"] + f["children"])
        rows = {r["id"]: r for r in out["index.json"]}
        self.assertEqual(rows["bp-000001"]["state"], "unreadable")
        self.assertNotIn("level", rows["bp-000001"])
        cands = out["candidates.json"]
        self.assertEqual({c["id"] for c in cands}, {i for i, r in rows.items() if r["state"] == "candidate"})
        self.assertEqual(f["included"], len(cands))
        self.assertEqual(sum(f["levels"].values()), len(cands))
        self.assertEqual(sum(a["candidates"] for a in out["areas.json"]), len(cands))
        for a in out["areas.json"]:
            self.assertEqual(a["candidates"], sum(c["area"] == a["area"] for c in cands))
            self.assertEqual(a["candidates"], sum(a["levels"].values()))
            mine = [r for r in rows.values() if not r.get("parent") and r["area"] == a["area"]]
            self.assertEqual(len(mine), sum(s["benchmarks"] for s in a["sub_counts"]))
            for s in a["sub_counts"]:
                in_sub = [r for r in mine if r["sub"] == s["sub"]]
                self.assertEqual(s["benchmarks"], len(in_sub))
                self.assertEqual(s["candidates"], sum(r["state"] == "candidate" for r in in_sub))

    def test_arrivals_are_distinct_top_level_records_in_n_calendar_days(self):
        for n, age in [(11, 0), (12, 0), (13, 6), (14, 7), (16, 29), (17, 30), (18, -1)]:
            self.state["by_id"][f"bp-{n:06d}"]["first_seen"] = (TODAY - dt.timedelta(days=age)).isoformat()
        out = export.build(self.state, self.priorities, TODAY, STATE)
        arrivals = out["new.json"]
        for days in (7, 30):
            dates = {(TODAY - dt.timedelta(days=i)).isoformat() for i in range(days)}
            expected = [b for b in self.state["benchmarks"] if not b.get("parent") and b["first_seen"] in dates]
            self.assertCountEqual([x["id"] for x in arrivals[f"last_{days}"]], [b["id"] for b in expected])
            self.assertEqual(sum(a[f"new_{days}"] for a in out["areas.json"]), len(expected))
            self.assertEqual(sum(arrivals["by_day"].get(d, 0) for d in dates), len(expected))
        self.assertEqual(arrivals["by_day"], Counter(x["first_seen"] for x in arrivals["last_30"]))
