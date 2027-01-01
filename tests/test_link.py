"""bp.link and the mismatch sentences of bp.collect.adapter. No network.

    python3 -m unittest tests.test_link -v
"""
from __future__ import annotations

import unittest
from unittest.mock import patch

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
        self.assertEqual(link.row_status(r)[0], "listed")
        r["status"] = "Working"
        self.assertEqual(link.row_status(r)[0], "adapter_working")


class AdapterHistory(unittest.TestCase):
    def test_newer_sheet_without_a_pr_can_replace_a_stale_claim(self):
        rows = [row("Example", "Under Review", sheet="v1.0"), row("Example", "Working")]
        status = {"status": "adapter_review", "adapter_rows": [{"sheet": r["sheet"], "row": 2} for r in rows]}
        st = {"adapter": {"rows": rows}, "benchmarks": [bench("x", "Example")], "harbor_status": {"x": status}}
        with patch.object(link.common, "read_jsonl", return_value=[]):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertEqual(status["status"], "adapter_working")
        self.assertNotIn("adapter_prs", status)

    def test_explicit_exclusion_blocks_only_the_conflicting_dataset(self):
        idx = link.Index([bench("a", "Example"), bench("b", "Example Pro")])
        prs = {"wrong": {"slug": "example", "pool_ids": ["a"]}, "right": {"slug": "example-pro", "pool_ids": ["b"]}}
        owners, pending = link.pr_owners(idx, prs, {}, exclusions={"wrong": "a", "right": "a"})
        self.assertEqual(owners, {"right": {"b"}})
        self.assertFalse(pending)

    def test_migration_chain_keeps_the_exact_version(self):
        idx = link.Index([bench("root", "Example"), bench("v2", "Example v2", "root")])
        prs = {
            "old": {"slug": "example-v2"},
            "middle": {"slug": "example_v2", "refs": ["old"]},
            "new": {"slug": "example-v2", "refs": ["middle"]},
            "unrelated": {"slug": "example", "refs": ["new"]},
        }
        owners, tentative = link.pr_owners(idx, prs, {"old": {"v2"}})
        self.assertEqual(owners["new"], {"v2"})
        self.assertEqual(tentative, {"unrelated"})

    def test_short_name_needs_a_consistent_id(self):
        idx = link.Index([bench("x", "Example benchmark", repo="dev/example"),
                          bench("y", "Example Pro", repo="dev/pro")])
        prs = {
            "short": {"slug": "example", "pool_ids": ["x"]},
            "conflict": {"slug": "example", "pool_ids": ["x"], "repos": ["dev/pro"]},
            "ambiguous": {"slug": "example", "pool_ids": ["x", "y"]},
        }
        self.assertEqual(link.pr_owners(idx, prs, {}), ({"short": {"x"}}, set()))

    def test_one_current_row_per_version_keeps_the_original_sheet(self):
        older = row("Example", "Under Review", sheet="v1.0", prs=[PR], states={PR: {"state": "closed"}})
        newer = row("Example", "Working")
        other = row("Example Lite", "To be taken", n=3)
        st = {"adapter": {"rows": [older, newer, other]},
              "benchmarks": [bench("x", "Example"), bench("lite", "Example Lite", "x")],
              "harbor_status": {
                  "x": {"status": "listed", "adapter_rows": [{"sheet": r["sheet"], "row": 2} for r in (older, newer)]},
                  "lite": {"status": "listed", "adapter_row": {"sheet": "v2.0", "row": 3}}}}
        pr = {"url": PR2, "slug": "example", "state": "open", "updated_at": "2026-12-01"}
        with patch.object(link.common, "read_jsonl", return_value=[pr]), patch.object(
                link.common, "read_json", return_value={PR2: {"id": "x", "scope": "Public subset"}}):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertTrue(older["superseded"])
        self.assertEqual(older["prs"], [PR])
        self.assertIsNone(older["mismatch"])
        self.assertEqual(st["harbor_status"]["x"]["adapter_row"]["sheet"], "v2.0")
        self.assertEqual(newer["pr_state"]["scope"], "Public subset")
        self.assertNotIn("superseded", other)
        self.assertIsNone(other["pr_state"])

    def test_new_adapter_files_only(self):
        repo = "harbor-index/adapters"
        node = {"url": f"https://github.com/{repo}/pull/1", "state": "OPEN", "isDraft": False,
                "title": "[WIP] Adapter: example", "body": f"Migrated from {PR}. bp-000123 https://github.com/Org/Example",
                "updatedAt": "2026-12-01", "mergedAt": None, "files": {"nodes": []}}
        files = node["files"]["nodes"]
        files.append({"path": "src/example/README.md", "changeType": "MODIFIED"})
        self.assertIsNone(adapter.adapter_pr(repo, node))
        files.append({"path": "src/example/adapter.py", "changeType": "ADDED"})
        pr = adapter.adapter_pr(repo, node)
        self.assertEqual((pr["slug"], pr["refs"], pr["wip"]), ("example", [PR], True))
        self.assertEqual((pr["pool_ids"], pr["repos"]), (["bp-000123"], ["org/example"]))
        files.append({"path": "src/second/adapter.py", "changeType": "ADDED"})
        self.assertIsNone(adapter.adapter_pr(repo, node))

    def test_move_and_parallel_work_do_not_duplicate_a_benchmark(self):
        legacy = PR.replace("harbor-framework", "laude-institute")
        listed = row("Example", "Working", prs=[legacy], states={legacy: {"state": "closed"}})
        st = {"adapter": {"rows": [listed]}, "benchmarks": [bench("x", "Example"), bench("y", "Example Verified")],
              "harbor_status": {"x": {"status": "adapter_working", "adapter_row": {"sheet": "v2.0", "row": 2}},
                                "y": {"status": "none"}}}
        new = "https://github.com/harbor-index/adapters/pull/2"
        other = "https://github.com/harbor-framework/adapters/pull/2"
        prs = [{"url": PR, "slug": "example", "state": "closed", "updated_at": "2026-11-03"},
               {"url": new, "slug": "example", "state": "open", "updated_at": "2026-11-01", "refs": [PR]},
               {"url": other, "slug": "example", "state": "open", "updated_at": "2026-11-02", "draft": True}]
        with patch.object(link.common, "read_jsonl", return_value=prs):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertEqual(listed["pr"], new)
        self.assertEqual(listed["status"], "Working")
        self.assertEqual(len(listed["pr_states"]), 3)
        self.assertEqual(st["harbor_status"]["x"]["status"], "adapter_review")
        self.assertEqual(st["harbor_status"]["y"], {"status": "none"})

    def test_unlisted_and_merged(self):
        st = {"adapter": {}, "benchmarks": [bench("x", "Example Pro", repo="acme/example-pro")], "harbor_status": {}}
        with patch.object(link.common, "read_jsonl", return_value=[
            {"url": PR, "slug": "example-pro", "repos": ["acme/example-pro"], "state": "open", "updated_at": "2026-11-01"}
        ]):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertEqual(st["harbor_status"]["x"]["status"], "adapter_review")
        self.assertEqual(adapter.deciding([(PR, {"state": "closed"}), (PR2, {"state": "merged"})])[0], PR2)

    def test_ambiguous_folders_and_conflicting_papers(self):
        idx = link.Index([
            bench("agents", "APEX-Agents"), bench("reasoning", "Apex"),
            bench("a", "RoboEscape", repo="FudanCVL/RoboEscape"),
            bench("b", "RoboEscape"), bench("books", "Rec Books", repo="o/rec"),
            bench("c", "Unique") | {"arxiv": "2601.00001"},
            bench("d", "Single", repo="owner/single"), bench("e", "Another", repo="unrelated/single"),
        ])
        prs = {
            "sheet": {"slug": "apex"},
            "collision": {"slug": "apex"},
            "move": {"slug": "apex", "refs": ["sheet"]},
            "duplicate": {"slug": "roboescape", "refs": ["sheet"]},
            "upstream": {"slug": "roboescape", "repos": ["fudancvl/roboescape"]},
            "wrong_paper": {"slug": "unique", "papers": ["2601.00002"]},
            "wrong_repo": {"slug": "single", "repos": ["unrelated/single"]},
            "other_split": {"slug": "rec", "repos": ["o/rec"]},
        }
        owners, tentative = link.pr_owners(idx, prs, {"sheet": {"agents"}})
        self.assertEqual(owners, {"sheet": {"agents"}, "move": {"agents"}, "upstream": {"a"}})
        self.assertFalse(tentative)

    def test_folder_only_cannot_confirm_work_or_overrule_an_open_pr(self):
        st = {"adapter": {}, "benchmarks": [bench("x", "Example")], "harbor_status": {}}
        possible = {"url": PR, "slug": "example", "state": "merged", "updated_at": "2026-12-12"}
        with patch.object(link.common, "read_jsonl", return_value=[possible]):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertEqual(st["harbor_status"]["x"]["status"], "none")
        self.assertTrue(st["harbor_status"]["x"]["adapter_prs"][0]["unverified"])
        active = {"url": PR2, "slug": "example", "state": "open", "updated_at": "2026-12-11", "pool_ids": ["x"]}
        with patch.object(link.common, "read_jsonl", return_value=[possible, active]):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertEqual(st["harbor_status"]["x"]["status"], "adapter_review")
        self.assertEqual(st["harbor_status"]["x"]["adapter_prs"][0]["url"], PR2)

    def test_checked_links_override_a_wrong_sheet_url(self):
        listed = row("DeepResearch Bench", "Working", prs=[PR], states={PR: {"state": "closed"}})
        st = {"adapter": {"rows": [listed]}, "benchmarks": [bench("old", "DeepResearch Bench"), bench("new", "Deep Research Bench II")],
              "harbor_status": {"old": {"status": "adapter_working", "adapter_row": {"sheet": "v2.0", "row": 2}}}}
        new = "https://github.com/harbor-framework/adapters/pull/51"
        prs = [{"url": PR, "slug": "deepresearch-bench", "state": "closed", "updated_at": "2026-11-18"},
               {"url": new, "slug": "deepresearch-bench", "state": "open", "updated_at": "2026-12-18", "refs": [PR]}]
        with patch.object(link.common, "read_jsonl", return_value=prs), \
             patch.object(link.common, "read_json", return_value={PR: {"id": "new"}}):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertEqual(listed["pr"], "")
        self.assertIn("Deep Research Bench II", listed["mismatch"])
        self.assertNotIn("adapter_prs", st["harbor_status"]["old"])
        self.assertEqual([p["url"] for p in st["harbor_status"]["new"]["adapter_prs"]], [new, PR])

    def test_exact_hub_dataset_outranks_a_paper_link_to_it(self):
        url = "https://hub.harborframework.com/datasets/Enterprise-Bench/l1-l2-bench"
        paper = bench("x", "EnterpriseBench", links=[url])
        dataset = bench("y", "l1 l2 bench", links=[url])
        dataset["links"][0]["kind"] = "data"
        self.assertEqual(link.Index([paper, dataset]).by_links([url], "EnterpriseBench"), "y")
        ref = {"sheet": "v2.0", "row": 2}
        st = {"adapter": {"rows": [row("EnterpriseBench", link_url=url)]}, "benchmarks": [paper, dataset],
              "harbor_status": {"x": {"status": "hub", "adapter_row": ref}, "y": {"status": "hub"}}}
        with patch.object(link.common, "read_jsonl", return_value=[]):
            link.apply_adapter_prs(st, link.common.STATE)
        self.assertIsNone(st["harbor_status"]["x"]["adapter_row"])
        self.assertEqual(st["harbor_status"]["y"]["adapter_row"], ref)

    def test_migrated_open_pr_does_not_resurrect_closed_work(self):
        moved = {"state": "open", "migrated": True, "updated_at": "2026-12-10"}
        self.assertEqual(adapter.deciding([(PR, moved), (PR2, {"state": "closed"})])[0], PR2)
        self.assertEqual(link.row_status({"pr_state": moved, "status": "Under Review"})[0], "listed")
        reopened = {"state": "open", "draft": True, "updated_at": "2026-12-01"}
        self.assertEqual(adapter.deciding([(PR, moved), (PR2, reopened)])[0], PR2)

    def test_incremental_inventory_reads_reopened_pr(self):
        old = {"url": PR, "slug": "example", "state": "closed", "updated_at": "2026-12-01"}
        reopened = {"url": PR, "state": "OPEN", "isDraft": False, "title": "Adapter: example",
                    "body": "", "updatedAt": "2026-12-12", "mergedAt": None,
                    "files": {"pageInfo": {"hasNextPage": False},
                              "nodes": [{"path": "adapters/example/adapter.py", "changeType": "ADDED"}]}}
        page = {"nodes": [reopened], "pageInfo": {"hasNextPage": False}}
        with patch.object(adapter, "ROOTS", {"harbor-framework/harbor": "adapters"}), \
             patch.object(adapter, "query_github", return_value={"repository": {"pullRequests": page}}), \
             patch.object(adapter.common, "read_jsonl", return_value=[old]), \
             patch.object(adapter.common, "write_jsonl") as write:
            current = adapter.refresh_inventory(False)
        self.assertEqual(current[PR]["state"], "open")
        self.assertEqual(write.call_args.args[1], [current[PR]])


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
    def test_header_without_rows_is_not_a_complete_sheet(self):
        header = ",".join(names[0] for names in adapter.HEADERS.values())
        with self.assertRaisesRegex(adapter.SheetError, "no benchmark rows"):
            adapter.tidy_rows("v1.0", header, {})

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
    def test_missing_scan_reuses_only_matching_evidence_until_a_complete_rescan(self):
        b = bench("b", "Example", repo="o/r")
        key = ("github", "o/r")
        def build(scans, prior=None):
            rows, _ = link.build([b], {}, {}, [], scans, verbose=False, previous=prior)
            return rows[0]
        good = build({key: {"task_dirs": 1, "examples": ["task"]}})
        self.assertEqual(good["status"], "authors_harbor")
        for scans in ({}, {key: {"error": "429"}}, {key: {"truncated": True}}):
            self.assertEqual(build(scans, {"b": good}), good)
        self.assertEqual(build({key: {"files": 7}}, {"b": good})["status"], "none")
        b["repo"] = "o/new"
        self.assertEqual(build({}, {"b": good})["status"], "none")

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
            self.assertEqual(res["last_attempt"]["note"], "500 boom")
            self.assertEqual(res["checked"], good["checked"])
            self.assertFalse(link.scan_due(res))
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
