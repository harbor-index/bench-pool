"""Cross-check the site's counts against the records they describe."""
import datetime as dt
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from bp import common, export, priority
from bp.judge import queue, release, series, verify

STATE = Path(__file__).parent / "fixtures" / "state"
TODAY = dt.date(2026, 12, 5)


class ExportCounts(unittest.TestCase):
    def test_scope_uses_the_evaluation_and_count_sources_once(self):
        profile = {"tasks_count": 8, "collection_count": 60, "evidence": {
            "evaluation": ["paper"], "tasks_count": ["paper", "results"], "collection_count": ["repo"],
            "origin": ["credits"]}}
        self.assertEqual(export.evaluation_scope(profile)["scope_sources"], ["paper", "results", "repo"])

    def test_evidence_can_be_reassembled_without_changing_list_order(self):
        original = [dict(id=bid, highlight="Why", quotes={"tasks": "Task source"}, links=[],
                         release={"tasks": "public", "origin": ["expert_written"]}, scope_sources=["paper"],
                         best={"metric": "Pass", "score": 82}, best_reported=None,
                         score_evidence=[{"score": 82, "excluded": None}]) for bid in ("x", "y")]
        rows = [dict(c) for c in original]
        files = export.split_evidence(rows, [], {})
        self.assertEqual([c["id"] for c in rows], ["x", "y"])
        for row, prev in zip(rows, original):
            self.assertNotIn("score_evidence", row)
            self.assertNotIn("scope_sources", row)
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
            self.assertEqual(c["next_step"], "adapt" if stage == "closed" else "underway")

    def test_sampling_distinguishes_task_access_from_grading(self):
        bid = "bp-000006"
        row = self.priorities[bid]
        row.update(level="critical", adapter_eligible=False)
        for available, step in [(False, "access"), (True, "grading")]:
            row["tasks_accessible"] = available
            out = export.build(self.state, self.priorities, TODAY, STATE)
            candidate = common.by_id(out["candidates.json"])[bid]
            self.assertEqual(candidate["next_step"], step)
            self.assertEqual(candidate["level"], "critical")
            self.assertFalse(candidate["can_suggest"])

    def test_series_page_groups_editions_without_a_separate_rating(self):
        st = self.state
        root, child = "bp-000006", "bp-000007"
        profile = st["profiles"][root]
        profile.update(judged_by={"prompt": queue.PROFILE_VERSION}, input="paper", populations={}, edition=None)
        st["profiles"][child] = dict(profile, id=child, edition={"name": "Revision"}, input="revision")
        st["directories"] = series.directories(st)
        self.assertEqual(st["directories"], {root})
        stale = verify.fingerprint(verify.target_for(st["by_id"][root], st))
        st["reviews"][root] = dict(stars=4, fingerprint=stale)
        self.assertIsNone(verify.current(st, st["by_id"][root]))
        self.assertEqual(verify.pending(st, [root, child]), [st["by_id"][child]])
        out = export.build(st, common.by_id(priority.compute(st, TODAY)), TODAY, STATE)
        page = common.by_id(out["candidates.json"])[root]
        self.assertTrue(page["series_only"])
        self.assertIsNone(page["level"])
        self.assertFalse(page["can_suggest"])
        self.assertNotIn("needs_evidence", page)
        self.assertNotIn("next_step", page)
        self.assertEqual(out["meta.json"]["funnel"]["series"], 1)
        self.assertEqual(page["children"][0]["id"], child)

    def test_adapter_coverage_follows_the_selected_work_not_the_family_name(self):
        st = self.state
        root, edition = "bp-000006", "bp-000007"
        profile = st["profiles"][root]
        profile["judged_by"]["prompt"] = queue.PROFILE_VERSION
        st["profiles"][edition] = dict(profile, id=edition, edition={"name": "Revision"}, input="new")
        for bid, stars in [(root, 4), (edition, 3)]:
            key = verify.fingerprint(verify.target_for(st["by_id"][bid], st))
            st["reviews"][bid] = dict(stars=stars, fingerprint=key, note="Useful work")
        job, _ = next(series.comparisons(st))

        def suggestions():
            out = export.build(st, common.by_id(priority.compute(st, TODAY)), TODAY, STATE)
            child = common.by_id(out["index.json"])[edition]
            self.assertEqual(child["level"], "high")
            self.assertNotIn(edition, out["details.json"])
            detail = out[child["detail_file"]][edition]["assessment"]
            self.assertEqual(child["next_step"], detail["next_step"])
            if child.get("covered_by"):
                self.assertEqual(child["covered_by"], root)
                self.assertEqual(child["next_step"], "covered")
            self.assertEqual(common.by_id(out["candidates.json"])[root]["level"], "critical")
            adapter = out["adapter.json"]
            return {b["id"] for b in adapter["suggested"] + adapter["edition_suggestions"]} & {root, edition}

        self.assertEqual(suggestions(), set())
        choices = {bid: dict(sample=bid, reason="Distinct tasks") for bid in (root, edition)}
        st["series"][root] = dict(fingerprint=job["fingerprint"], editions=choices)
        self.assertEqual(suggestions(), {root, edition})
        with tempfile.TemporaryDirectory() as tmp:
            event = {"mode": "manual", "from": "high", "to": "medium", "actor": "reviewer"}
            common.write_json(Path(tmp) / "priority-reviews.json", {edition: [event]})
            out = export.build(st, common.by_id(priority.compute(st, TODAY)), TODAY, Path(tmp) / "state")
            child = common.by_id(out["index.json"])[edition]
            detail = out[child["detail_file"]][edition]["assessment"]
            for entry in (child, detail):
                self.assertEqual((entry["auto_level"], entry["level"]), ("high", "medium"))
                self.assertEqual(entry["manual_review"], event)
            page = common.by_id(out["candidates.json"])[root]
            self.assertEqual(page["level"], "critical")
            self.assertEqual(common.by_id(page["children"])[edition]["level"], "medium")
            self.assertNotIn(edition, common.by_id(out["adapter.json"]["edition_suggestions"]))
            choices[root] = dict(sample=edition, same_work=True, reason="Corrected tests")
            changed = export.build(st, common.by_id(priority.compute(st, TODAY)), TODAY, Path(tmp) / "state")
            fallback = common.by_id(changed["candidates.json"])[root]
            self.assertEqual((fallback["sampling"]["sample"], fallback["next_step"]), (root, "adapt"))
            self.assertIn(root, common.by_id(changed["adapter.json"]["suggested"]))
            self.assertEqual(choices[root]["sample"], edition)
            self.assertEqual(suggestions(), {edition})
            choices[root] = dict(sample=root, reason="Distinct tasks")
        st["harbor_status"][root]["status"] = "registry"
        self.assertEqual(suggestions(), {edition})
        choices[root] = dict(sample=edition, same_work=False, reason="Only a subset of the selected edition")
        self.assertEqual(suggestions(), {edition})
        choices[root] = dict(sample=edition, same_work=True, reason="Same tasks, corrected tests")
        self.assertEqual(suggestions(), set())
        for status in ("listed", "adapter_working", "adapter_review"):
            st["harbor_status"][root]["status"] = status
            out = export.build(st, common.by_id(priority.compute(st, TODAY)), TODAY, STATE)
            child = common.by_id(out["index.json"])[edition]
            self.assertEqual(child["next_step"], "underway")
            self.assertNotIn("covered_by", child)
            self.assertFalse(child["can_suggest"])
        st["harbor_status"][root]["status"] = "none"
        self.assertEqual(suggestions(), {edition})
        choices[edition] = dict(sample=None, reason="Unknown overlap")
        choices[root] = dict(sample=None, reason="Unknown overlap")
        self.assertEqual(suggestions(), set())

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
        self.assertEqual(sum(f["levels"].values()) + f["unrated"], len(cands))
        self.assertEqual(f["unrated"], sum(not c.get("level") for c in cands))
        self.assertEqual(sum(a["candidates"] for a in out["areas.json"]), len(cands))
        for a in out["areas.json"]:
            self.assertEqual(a["candidates"], sum(c["area"] == a["area"] for c in cands))
            self.assertEqual(sum(a["levels"].values()),
                             sum(1 for c in cands if c["area"] == a["area"] and c.get("level")))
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
