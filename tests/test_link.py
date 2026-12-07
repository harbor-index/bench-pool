"""bp.link and the mismatch sentences of bp.collect.adapter. No network.

    python3 -m unittest tests.test_link -v
"""
from __future__ import annotations

import unittest

from bp import link
from bp.collect import adapter


def bench(bid, name, parent=None, relation=None, links=(), repo=None, hf=None, aliases=()):
    return {"id": bid, "key": link.norm(name), "name": name, "aliases": list(aliases), "parent": parent,
            "relation": relation, "links": [{"url": u, "kind": "web"} for u in links], "repo": repo, "hf_dataset": hf,
            "arxiv": None}


def row(name, status="", link_url="", prs=(), states=None, sheet="v2.0", n=2, notes_links=()):
    states = states or {}
    first = prs[0] if prs else ""
    return {"sheet": sheet, "row": n, "name": name, "link": link_url, "status": status, "pr": first,
            "prs": list(prs), "pr_other_links": [], "notes_links": list(notes_links),
            "pr_state": ({"url": first, **states[first]} if first in states else None),
            "pr_states": [{"url": u, **states.get(u, {})} for u in prs] if len(prs) > 1 else [],
            "mismatch": adapter.mismatch(status, list(prs), states)}


PR = "https://github.com/harbor-framework/harbor/pull/249"
PR2 = "https://github.com/harbor-framework/harbor/pull/300"


class Keys(unittest.TestCase):
    def test_link_keys(self):
        self.assertEqual(link.link_keys("https://github.com/Owner/Repo.git/tree/main"), {("repo", "owner/repo")})
        self.assertEqual(link.link_keys("https://arxiv.org/pdf/2611.22085v2"), {("arxiv", "2611.22085")})
        self.assertEqual(link.link_keys("https://huggingface.co/papers/2611.22085"), {("arxiv", "2611.22085")})
        self.assertEqual(link.link_keys("https://huggingface.co/datasets/A/B"), {("hf", "a/b")})
        self.assertEqual(link.link_keys("https://hub.harborframework.com/datasets/datacurve/deep-swe"), {("hub", "datacurve/deep-swe")})
        self.assertEqual(link.link_keys("https://www.example.org/bench/"), {("site", "example.org/bench")})
        self.assertEqual(link.link_keys("https://deepswe.datacurve.ai"), {("site", "deepswe.datacurve.ai")})
        self.assertEqual(link.link_keys("https://github.com"), set())
        self.assertEqual(link.link_keys("https://github.com/harbor-framework/harbor/pull/1"), set())

    def test_family_key(self):
        self.assertEqual(link.family_key("Terminal-Bench 2.1"), link.family_key("terminal-bench"))
        self.assertEqual(link.family_key("SWE-bench Verified"), link.family_key("SWE-bench"))
        self.assertNotEqual(link.family_key("SWE-bench Pro"), link.family_key("SWE-bench"))


class Matching(unittest.TestCase):
    def setUp(self):
        self.idx = link.Index([
            bench("bp-1", "SWE-bench", repo="swe-bench/swe-bench", links=["https://www.swebench.com"]),
            bench("bp-2", "SWE-bench Verified", parent="bp-1", relation="subset"),
            bench("bp-3", "Other Name", links=["https://github.com/acme/widget"]),
            bench("bp-4", "Widget Bench", aliases=["WidgetBench"]),
            bench("bp-5", "KUMO"),
        ])

    def test_link_beats_name(self):
        # the row is called "Widget Bench" but links to bp-3's repository: the link wins
        self.assertEqual(self.idx.match("Widget Bench", ["https://github.com/acme/widget"]), ("bp-3", "link"))

    def test_name_when_no_link(self):
        self.assertEqual(self.idx.match("widgetbench", ["https://unknown.example/x"]), ("bp-4", "name"))

    def test_notes_links_after_name(self):
        self.assertEqual(self.idx.match("Nothing Like It", [], notes_links=["https://github.com/acme/widget"]),
                         ("bp-3", "notes link"))

    def test_family(self):
        self.assertEqual(self.idx.match("kumo-easy"), ("bp-5", "family"))
        # a family match never goes to a child, and a bare word without a version or split is not a family
        self.assertEqual(self.idx.match("kumo-hard-2"), ("bp-5", "family"))
        self.assertEqual(self.idx.match("swe-bench-lite"), (None, ""))     # family key "swe" is too short to trust
        self.assertEqual(self.idx.match("kumox"), (None, ""))

    def test_shared_link_tie_break(self):
        idx = link.Index([bench("a", "SWE-Atlas QnA", parent="c", relation="subset", repo="scaleapi/swe-atlas"),
                          bench("b", "SWE-Atlas Test Writing", parent="c", relation="subset", repo="scaleapi/swe-atlas"),
                          bench("c", "SWE-Atlas", repo="scaleapi/swe-atlas")])
        # the name decides between records that share a repository ...
        self.assertEqual(idx.match("SWE-Atlas Test Writing", ["https://github.com/scaleapi/SWE-Atlas"]), ("b", "link"))
        # ... then the one without a parent
        self.assertEqual(idx.match("Unrelated", ["https://github.com/scaleapi/SWE-Atlas"]), ("c", "link"))
        two = link.Index([bench("x", "One", repo="o/r"), bench("y", "Two", repo="o/r")])
        self.assertEqual(two.match("Three", ["https://github.com/o/r"]), (None, ""))

    def test_unmatched(self):
        self.assertEqual(self.idx.match("Brand New Thing", ["https://new.example"]), (None, ""))


class RowStatus(unittest.TestCase):
    def test_pr_outranks_sheet(self):
        r = row("X", "Working", prs=[PR], states={PR: {"state": "merged", "merged_at": "2026-10-02T00:00:00Z"}})
        self.assertEqual(link.row_status(r)[0], "adapter_merged")
        r = row("X", "To be taken", prs=[PR], states={PR: {"state": "open", "draft": False}})
        self.assertEqual(link.row_status(r)[0], "adapter_review")
        r = row("X", "Under Review", prs=[PR], states={PR: {"state": "open", "draft": True}})
        self.assertEqual(link.row_status(r)[0], "adapter_working")

    def test_sheet_when_no_pr(self):
        self.assertEqual(link.row_status(row("X", "Merged"))[0], "adapter_merged")
        self.assertEqual(link.row_status(row("X", "Under Review"))[0], "adapter_review")
        self.assertEqual(link.row_status(row("X", "Working"))[0], "adapter_working")
        self.assertEqual(link.row_status(row("X", "To be taken"))[0], "listed")
        self.assertEqual(link.row_status(row("X", "Already harbor format, analysis only"))[0], "listed")

    def test_closed_pr(self):
        r = row("X", "Under Review", prs=[PR], states={PR: {"state": "closed"}})
        self.assertEqual(link.row_status(r)[0], "adapter_working")


class Mismatch(unittest.TestCase):
    def test_sentences(self):
        m = adapter.mismatch("Working", [PR], {PR: {"state": "merged", "merged_at": "2026-10-02T09:00:00Z"}})
        self.assertEqual(m, "The sheet says Working but pull request harbor-framework/harbor#249 was merged on 2026-10-02.")
        m = adapter.mismatch("Merged", [PR], {PR: {"state": "open", "draft": False}})
        self.assertEqual(m, "The sheet says Merged but pull request harbor-framework/harbor#249 is still open.")
        m = adapter.mismatch("Merged", [PR], {PR: {"state": "closed", "closed_at": "2026-04-02T00:00:00Z"}})
        self.assertEqual(m, "The sheet says Merged but pull request harbor-framework/harbor#249 was closed without merging on 2026-04-02.")
        self.assertEqual(adapter.mismatch("Under Review", [], {}), "The sheet says Under Review but lists no pull request.")
        self.assertEqual(adapter.mismatch("Merged", [], {}), "The sheet says Merged but lists no pull request.")

    def test_agreement(self):
        self.assertIsNone(adapter.mismatch("Merged", [PR], {PR: {"state": "merged", "merged_at": "2026-10-02"}}))
        self.assertIsNone(adapter.mismatch("Under Review", [PR], {PR: {"state": "open"}}))
        self.assertIsNone(adapter.mismatch("Working", [PR], {PR: {"state": "open"}}))
        # an old closed PR and a newer open one: still under review
        self.assertIsNone(adapter.mismatch("Under Review", [PR, PR2], {PR: {"state": "closed"}, PR2: {"state": "open"}}))
        # unknown PR state (not read yet): no claim
        self.assertIsNone(adapter.mismatch("Merged", [PR], {}))


class Columns(unittest.TestCase):
    def test_by_header_name_and_missing(self):
        header = ["Harbor PR", "Name", "Benchmark Link", "Benchmark Domain", "Benchmark Description", "Priority",
                  "Saturated", "Agentic", "Include for paper", "Harbor Status", "Harbor Reviewer"]
        col = adapter.columns(header, "t")
        self.assertEqual(col["pr"], 0)
        self.assertEqual(col["name"], 1)
        self.assertNotIn("Harbor Reviewer", col)
        with self.assertRaises(adapter.SheetError):
            adapter.columns([h for h in header if h != "Harbor Status"], "t")

    def test_people_columns_dropped(self):
        text = ("Name,Benchmark Link,Benchmark Domain,Benchmark Description,Priority,Saturated,Agentic,"
                "Include for paper,Harbor Status,Harbor Reviewer,Harbor  Contributor/Translator,Harbor PR\n"
                "Foo,https://foo.example,d,desc,High,No (<20),agentic,,Working,Some Person,Other Person,"
                "\"https://github.com/a/b/pull/1\nhttps://github.com/a/b/pull/2\"\n")
        rows, _ = adapter.tidy_rows("v2.0", text, {})
        self.assertEqual(rows[0]["prs"], ["https://github.com/a/b/pull/1", "https://github.com/a/b/pull/2"])
        self.assertNotIn("Some Person", str(rows[0]))
        self.assertNotIn("Other Person", str(rows[0]))
        self.assertEqual(rows[0]["row"], 2)
        self.assertEqual(rows[0]["mode"], "agentic")


class Build(unittest.TestCase):
    def setUp(self):
        self.benchmarks = [
            bench("bp-1", "SWE-bench", repo="swe-bench/swe-bench"),
            bench("bp-2", "SWE-bench Verified", parent="bp-1", relation="subset"),
            bench("bp-3", "MCP Atlas", links=["https://scale.com/leaderboard/mcp_atlas"]),
            bench("bp-4", "MCP-Atlas (Harbor)", parent="bp-3", relation="port", repo="osmosis-ai/mcp-atlas-harbor"),
            bench("bp-5", "ATLAS-Finance", repo="acme/atlas-finance"),
            bench("bp-6", "Plain"),
            bench("bp-7", "Reviewed", links=["https://reviewed.example"]),
        ]
        self.adapter = {"rows": [
            row("SWE-bench", "Merged", "https://github.com/swe-bench/swe-bench", prs=[PR],
                states={PR: {"state": "merged", "merged_at": "2026-03-01T00:00:00Z"}}, sheet="v1.0", n=2),
            row("MCP Atlas", "Working", n=7),
            row("Reviewed", "Under Review", "https://reviewed.example", prs=[PR2], states={PR2: {"state": "open"}}, n=9),
            row("Nowhere", "To be taken", "https://nowhere.example", n=10),
        ]}
        self.harbor = {"registry": [{"name": "swe-bench", "version": "1.0"}], "hub": []}

    def run_build(self, scans=None, profiles=()):
        rows, info = link.build(self.benchmarks, self.adapter, self.harbor, list(profiles), scans or {}, verbose=False)
        return {r["id"]: r for r in rows}, info

    def test_precedence_and_family(self):
        out, info = self.run_build()
        self.assertEqual(out["bp-1"]["status"], "registry")                 # registry beats a merged adapter
        self.assertEqual(out["bp-1"]["adapter_row"], {"sheet": "v1.0", "row": 2})
        self.assertEqual(out["bp-2"]["status"], "none")                     # the child keeps its own status
        self.assertEqual(out["bp-2"]["family_status"], "registry")
        self.assertTrue(any(e.get("family") for e in out["bp-2"]["evidence"]))
        self.assertEqual(out["bp-3"]["status"], "third_party_harbor")       # port child beats "Working"
        self.assertEqual(out["bp-4"]["status"], "third_party_harbor")
        self.assertEqual(out["bp-7"]["status"], "adapter_review")
        self.assertEqual(out["bp-6"]["status"], "none")
        self.assertEqual(info["unlinked"], ["Nowhere (v2.0 row 10)"])
        self.assertEqual(info["stats"]["adapter_linked"], 3)

    def test_authors_from_scan_and_profile(self):
        scans = {("github", "acme/atlas-finance"): {"checked": "2026-12-05", "error": None, "task_dirs": 0, "examples": [],
                                                    "adapter_dirs": ["adapters/atlas"], "readme": ["says Harbor format"]}}
        out, _ = self.run_build(scans)
        self.assertEqual(out["bp-5"]["status"], "authors_harbor")
        profiles = [{"id": "bp-6", "harbor_format": {"value": "authors", "quote": "Tasks are distributed in Harbor format.", "url": "u"}}]
        out, _ = self.run_build(profiles=profiles)
        self.assertEqual(out["bp-6"]["status"], "authors_harbor")
        # a failed scan is not a "no" and gives nothing
        out, _ = self.run_build({("github", "acme/atlas-finance"): {"error": "500 boom", "checked": "2026-12-05"}})
        self.assertEqual(out["bp-5"]["status"], "none")

    def test_hub_beats_authors(self):
        self.harbor["hub"] = [{"slug": "acme/atlas-finance", "title": "atlas-finance", "links": []}]
        profiles = [{"id": "bp-5", "harbor_format": {"value": "authors", "quote": "q", "url": "u"}}]
        out, _ = self.run_build(profiles=profiles)
        self.assertEqual(out["bp-5"]["status"], "hub")
        self.assertEqual({e["kind"] for e in out["bp-5"]["evidence"]}, {"hub", "paper"})


class ScanCache(unittest.TestCase):
    def test_failed_rescan_keeps_good_answer(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        good = {"checked": "2026-11-01", "error": None, "task_dirs": 3, "examples": ["tasks/a"], "readme": []}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(link, "SCAN_DIR", Path(tmp)):
            link.common.write_json(link.scan_path("github", "o/r"), good)
            with mock.patch.object(link, "scan_github", side_effect=link.FetchError("u", 500, "boom")):
                res = link.run_scan("github", "o/r")
            self.assertEqual(res["task_dirs"], 3)
            self.assertIn("last_attempt", res)
            self.assertTrue(link.scan_hit(res))
            self.assertEqual(link.common.read_json(link.scan_path("github", "o/r"))["task_dirs"], 3)
            # with no earlier answer, the error is stored as an error, not as "no task files"
            with mock.patch.object(link, "scan_github", side_effect=link.FetchError("u", 500, "boom")):
                res = link.run_scan("github", "o/new")
            self.assertTrue(res["error"])
            self.assertIsNone(link.scan_hit(res))


class TaskFiles(unittest.TestCase):
    def test_task_dirs(self):
        paths = ["tasks/a/task.toml", "tasks/a/instruction.md", "tasks/a/environment/Dockerfile",
                 "tasks/b/task.toml", "pyproject.toml", "task.toml", "instruction.md"]
        self.assertEqual(link.task_dirs(paths), [".", "tasks/a"])

    def test_readme_signs(self):
        self.assertTrue(link.readme_signs("Tasks are packaged in [Harbor](https://github.com/laude-institute/harbor) format"))
        self.assertTrue(link.readme_signs("harbor run -c job.yaml"))
        self.assertEqual(link.readme_signs("Push the image to your Harbor registry at harbor.example.com"), [])
        # a link to the Harbor repository alone ("we evaluated with Harbor") is not a hit
        res = {"error": None, "task_dirs": 0, "readme": link.readme_signs("see https://github.com/harbor-framework/harbor")}
        self.assertEqual(res["readme"], ["links to the Harbor repository"])
        self.assertIsNone(link.scan_hit(res))


if __name__ == "__main__":
    unittest.main()
