"""Cross-check the site's counts against the records they describe."""
import datetime as dt
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from bp import common, export, priority
from bp.judge import release

STATE = Path(__file__).parent / "fixtures" / "state"
TODAY = dt.date(2026, 12, 5)


class ExportCounts(unittest.TestCase):
    def test_evidence_can_be_reassembled_without_changing_list_order(self):
        original = [dict(id=bid, highlight="Why", quotes={"tasks": "Task source"}, links=[],
                         release={"tasks": "public", "origin": ["expert_written"]},
                         best={"metric": "Pass", "score": 82}, best_reported=None,
                         score_evidence=[{"score": 82, "excluded": None}]) for bid in ("x", "y")]
        rows = [dict(c) for c in original]
        files = export.split_evidence(rows)
        self.assertEqual([c["id"] for c in rows], ["x", "y"])
        for row, prev in zip(rows, original):
            self.assertNotIn("score_evidence", row)
            self.assertEqual(row["best"], {"metric": "Pass"})
            self.assertEqual(row["release"], {"tasks": "public"})
            detail = files[row["detail_file"]][row["id"]]
            self.assertEqual({k: (row | detail)[k] for k in prev}, prev)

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

    def test_release_rows_route_versions_and_keep_unmatched_readings_pending(self):
        card = dict(model="Demo", vendor="Lab", url="https://example.org/model", published="2026-11-01")
        self.state["model_cards"]["benchmarks"] = [
            dict(name=name, radar_id=rid, cards=[card])
            for rid, name in [("base", "SWE-bench"), ("other", "Unlisted benchmark")]
        ]
        self.state["task_scopes"] = {"bp-000001": {"name": "SWE-bench", "protocols": {
            "SWE-bench": {"kind": "direct"},
            "SWE-bench mini": {"kind": "variant"},
            "SWE-bench Pro": {"kind": "shared_tasks", "target": "bp-000003"},
        }}}
        labels = ["SWE-bench Verified", "SWE-bench mini", "SWE-bench Pro (test)"]
        cells = [dict(radar_id="base", label=label, value="42", header="Demo", table=1, row=i, column=2)
                 for i, label in enumerate(labels, 2)]
        report = dict(id="one", card=card, checked="2026-12-01", sha256="abc", cells=cells)
        self.state["release_reports"] = [report, dict(report, id="two", last_error="timeout")]
        results = [dict(radar_id=rid, model="Demo", label=label, value="42", quote=label + " 42", block="page-1")
                   for rid, label in [("base", labels[0]), ("other", "Unlisted benchmark")]]
        self.state["release_readings"] = [dict(report, results=results, prompt=release.VERSION, model="reader")]
        leads, readings = priority.report_rows(self.state, TODAY)
        self.assertEqual(leads["bp-000001"][0]["via"], "SWE-bench Verified")
        self.assertEqual(leads["bp-000001"][1]["scope"], "variant")
        self.assertEqual([r["label"] for r in leads["bp-000003"]], ["SWE-bench Pro (test)"])
        self.assertEqual(readings["bp-000001"][0]["via"], "SWE-bench Verified")
        out = export.build(self.state, self.priorities, TODAY, STATE)
        self.assertNotIn("via", common.by_id(out["candidates.json"])["bp-000001"]["report_readings"][0])
        self.assertEqual(out["meta.json"]["report_review"], dict(reports=2, queued=1, items=[card], tables=1, readings=1, pending=1))

    def test_adapter_progress_distinguishes_sheet_and_pull_request(self):
        self.assertEqual(export.adapter_stage({"status": "Working", "pr_state": {"state": "open"}}), "Under Review")
        self.assertEqual(export.adapter_stage({"status": "Under Review", "pr_state": {"state": "closed"}}), "Closed")
        self.assertEqual(export.adapter_stage({"status": "Working", "pr_state": {"state": "closed"}}), "Working")
        self.assertEqual(export.adapter_stage({"status": "Working", "pr_state": {"state": "merged"}}), "Merged")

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
