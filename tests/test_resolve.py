"""Tests for bp/resolve.py: name keys, parent rules, id permanence, screen seeding. No network."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bp import common, resolve  # noqa: E402


def cand(rid, title, origin="leaderboard", links=(), boards=(), authors=(), published=None, **extra):
    c = {"rid": rid, "title": title, "summary": f"{title} summary", "links": [{"url": u, "kind": resolve.link_kind(u)} for u in links],
         "published": published, "first_seen": None, "sources": list(boards) or [origin], "authors": list(authors),
         "orgs": [], "metrics": {}, "origin": origin}
    if boards:
        c["_boards"] = list(boards)
    c.update(extra)
    return c


def bench(rid, name):
    return {"id": rid, "bench": True, "why": "", "name": name, "mode": "agentic", "area": 1, "sub": "Other", "mm": False,
            "judged_by": {"backend": "legacy", "model": "m", "prompt": "legacy-2"}, "judged_at": None}


def run(cands, screen=None, ids=None, aliases=None, families=None):
    screen = screen if screen is not None else {c["rid"]: bench(c["rid"], c["title"]) for c in cands}
    ids = ids if ids is not None else {"next": 1, "by_key": {}, "by_record": {}, "merged": {}}
    res = resolve.Resolver(copy.deepcopy(cands), screen, ids, resolve.Keys(aliases or {}),
                           families or {"parent": [], "separate": [], "name": {}})
    groups = res.run()
    return groups, ids, res


def by_name(groups, name):
    keys = resolve.Keys({})
    hits = [g for g in groups if keys.new(name) in g["_names"]]
    assert len(hits) == 1, (name, [g["name"] for g in hits])
    return hits[0]


def parent_name(groups, g):
    return next((p["name"] for p in groups if p["id"] == g["parent"]), None)


LB = "LLM Stats"
FAMILY = [
    cand("lb-swebench", "SWE-bench", links=["https://github.com/SWE-bench/SWE-bench"], boards=[LB]),
    cand("lb-swebenchverified", "SWE-bench Verified", boards=[LB]),
    cand("lb-swebenchpro", "SWE-Bench Pro", links=["https://github.com/scaleapi/SWE-bench_Pro-os"], boards=[LB]),
    cand("lb-swelancer", "SWE-Lancer", boards=[LB]),
    cand("lb-swesweep", "SWE-sweep", boards=[LB]),
    cand("al-deepswe", "deepswe", origin="adapter_list"),
    cand("lb-deepswe11", "DeepSWE 1.1", boards=[LB]),
    cand("lb-frontierswe", "FrontierSWE", boards=[LB]),
    cand("lb-frontiersweimpl", "FrontierSWE (Impl.)", boards=[LB]),
    cand("lb-sweatlas", "SWE-Atlas", boards=[LB]),
    cand("lb-sweatlastestwriting", "SWE Atlas - Test Writing", boards=[LB]),
    cand("hub-scaleaisweatlastw", "swe atlas tw", origin="harbor", _hub_org="scale-ai",
         links=["https://hub.harborframework.com/datasets/scale-ai/swe-atlas-tw"]),
    cand("lb-mcpatlas", "MCP Atlas", boards=[LB]),
    cand("r-55b4a35eb1", "Osmosis-AI/mcp-atlas-harbor", origin="radar", links=["https://github.com/Osmosis-AI/mcp-atlas-harbor"]),
    cand("lb-osworld", "OSWorld", boards=[LB]),
    cand("lb-osworldpro", "OSWorld-Pro", boards=[LB]),
    cand("lb-math", "MATH", boards=["Epoch AI"]),
    cand("lb-mathhard", "MATH Hard", boards=[LB]),
]
SCREEN = {c["rid"]: bench(c["rid"], c["title"]) for c in FAMILY}
SCREEN["hub-scaleaisweatlastw"] = bench("hub-scaleaisweatlastw", "SWE-Atlas Test Writing")
SCREEN["r-55b4a35eb1"] = bench("r-55b4a35eb1", "MCP-Atlas (Harbor)")
SCREEN["al-deepswe"] = bench("al-deepswe", "DeepSWE")


class KeyRules(unittest.TestCase):
    def test_spelling_insensitive(self):
        k = resolve.Keys({})
        self.assertEqual(k.new("SWE-Atlas Test Writing"), k.new("SWE Atlas - Test Writing"))
        self.assertEqual(k.new("OSWorld 2.0"), k.new("OSWorld v2"))
        self.assertEqual(k.new("Era by Eon Benchmark"), k.new("Era by Eon"))
        self.assertEqual(k.new("Long-Horizon Terminal-Bench (LHTB)"), k.new("Long-Horizon Terminal-Bench"))

    def test_symbols_keep_benchmarks_apart(self):
        k = resolve.Keys({})
        self.assertNotEqual(k.new("SWE-Bench++"), k.new("SWE-bench"))
        self.assertNotEqual(k.new("τ-bench"), k.new("Δτ-Bench"))
        self.assertNotEqual(k.old("MBPP+"), k.old("MBPP"))        # a plus sign is part of the name, in every key

    def test_aliases(self):
        k = resolve.Keys({"HLE": "Humanity's Last Exam"})
        self.assertEqual(k.new("HLE"), k.new("Humanity's Last Exam"))

    def test_split_child(self):
        rels = lambda n: [(b, r) for b, r, _ in resolve.split_child(n)]
        self.assertIn(("DeepSWE", "version"), rels("DeepSWE 1.1"))
        self.assertIn(("FrontierSWE", "subset"), rels("FrontierSWE (Impl.)"))
        self.assertIn(("MCP-Atlas", "port"), rels("MCP-Atlas (Harbor)"))
        self.assertIn(("SWE Atlas", "subset"), rels("SWE Atlas - Test Writing"))
        self.assertIn(("SWE-bench", "subset"), rels("SWE-bench Verified"))
        self.assertIn(("MATH", "subset"), rels("MATH-500"))                 # a size, not a version
        self.assertEqual(rels("SWE-Bench Pro"), [])                         # an open word: no rule
        self.assertEqual(rels("GSM8K"), [])                                 # a number glued to the name
        self.assertEqual(rels("CorpusQA 1M"), [])

    def test_abbreviation(self):
        self.assertTrue(resolve.abbreviates("swe atlas tw", "SWE-Atlas Test Writing"))
        self.assertTrue(resolve.abbreviates("gdb", "GraphicDesignBench"))
        self.assertFalse(resolve.abbreviates("tasktrove swegym tasks patched v2", "SWE-Gym"))


class ParentRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups, cls.ids, cls.res = run(FAMILY, SCREEN)

    def check(self, name, parent, relation):
        g = by_name(self.groups, name)
        self.assertEqual(parent_name(self.groups, g), parent, name)
        self.assertEqual(g["relation"], relation, name)

    def test_checkset_cases(self):
        self.check("DeepSWE 1.1", "DeepSWE", "version")
        self.check("FrontierSWE (Impl.)", "FrontierSWE", "subset")
        self.check("SWE-Atlas Test Writing", "SWE-Atlas", "subset")
        self.check("MCP-Atlas (Harbor)", "MCP Atlas", "port")
        self.check("SWE-bench Verified", "SWE-bench", "subset")
        self.check("SWE-Bench Pro", None, None)
        self.check("OSWorld", None, None)

    def test_same_benchmark_two_spellings_is_one_record(self):
        g = by_name(self.groups, "SWE Atlas - Test Writing")
        self.assertIs(g, by_name(self.groups, "SWE-Atlas Test Writing"))
        self.assertEqual(sorted(g["rids"]), ["hub-scaleaisweatlastw", "lb-sweatlastestwriting"])

    def test_same_first_word_stays_separate(self):
        for name in ("SWE-Lancer", "SWE-sweep", "OSWorld-Pro"):
            self.check(name, None, None)

    def test_generic_parent_needs_evidence(self):
        # "MATH" is an ordinary word; LLM Stats and Epoch AI are different boards: no evidence.
        self.check("MATH Hard", None, None)

    def test_display_name_prefers_authors_spelling(self):
        self.assertEqual(by_name(self.groups, "deepswe")["name"], "DeepSWE")

    def test_families_override(self):
        fam = {"parent": [{"child": "MATH Hard", "parent": "MATH", "relation": "subset", "why": "test"}],
               "separate": [{"name": "SWE-bench Verified", "from": "SWE-bench", "why": "test"}], "name": {}}
        groups, _, _ = run(FAMILY, SCREEN, families=fam)
        self.assertEqual(parent_name(groups, by_name(groups, "MATH Hard")), "MATH")
        self.assertIsNone(by_name(groups, "SWE-bench Verified")["parent"])


class SameNameRecords(unittest.TestCase):
    def test_short_name_requires_matching_sources_and_preserves_the_oldest_id(self):
        paper = "https://arxiv.org/abs/2601.01010"
        cs = [cand("lb-demo", "DEMO"), cand("r-1", "DEMO", origin="own"),
              cand("r-2", "DEMO", origin="own", links=["https://arxiv.org/abs/2601.01011"])]
        plain, ids, resolver = run(cs)
        self.assertEqual(len(plain), 3)
        names = ids["by_record"].copy()
        found = {names[r]: [{"url": paper, "kind": "paper", "from": "radar catalog"}]
                 for r in ("lb-demo", "r-1")}
        for _ in range(2):
            res = resolve.Resolver(cs, resolver.screen, ids, resolver.keys, resolver.families, found)
            benches = res.run()
            self.assertEqual(len(benches), 2)
            self.assertEqual(ids["by_record"]["lb-demo"], min(found))
            self.assertEqual(ids["by_record"]["r-1"], min(found))
            self.assertEqual(ids["by_record"]["r-2"], names["r-2"])
            self.assertEqual(ids["merged"], {max(found): min(found)})
            self.assertEqual(ids["next"], 4)

    def test_snapshot_reconciliation_is_idempotent_and_preserves_variants(self):
        links = ["https://arxiv.org/abs/2601.01010", "https://github.com/team/demo"]
        cs = [cand("lb-demo", "DEMO", links=links), cand("r-1", "DEMO", origin="own", links=links)]
        plain, ids, _ = run(cs)
        self.assertEqual(len(plain), 1)
        base = resolve.Resolver.public(plain[0])
        b2 = dict(base, id="bp-000002", rids=["r-1"])
        base["rids"] = ["lb-demo"]
        ids["by_record"]["r-1"] = b2["id"]
        ids["next"] = 4
        child = dict(base, id="bp-000003", name="DEMO Lite", parent=b2["id"], relation="subset", rids=["lb-lite"])
        rows, redirects = resolve.reconcile([b2, base, child], [], ids)
        self.assertEqual(redirects, {b2["id"]: base["id"]})
        self.assertEqual(ids["by_record"]["r-1"], base["id"])
        self.assertEqual(rows[1]["parent"], base["id"])
        self.assertEqual(resolve.reconcile(rows, [], ids), (rows, {}))
        others = [dict(b2, hf_dataset="a/one"), dict(base, hf_dataset="b/two")]
        self.assertEqual(resolve.reconcile(others, [], ids), (others, {}))

    def test_distinct_adapter_and_paper_keep_their_own_sources(self):
        from bp import link

        hub = "https://hub.harborframework.com/datasets/tasks/demo"
        adapter = dict(name="Demo-Bench", link=hub, notes_links=["https://github.com/tasks/demo-bench"])
        paper = cand("arxiv-2601-01010", "DemoBench", origin="radar",
                     links=["https://arxiv.org/abs/2601.01010", "https://github.com/lab/firmbench"])
        sheet = cand("al-demobench", "Demo-Bench", origin="adapter_list", links=[hub])
        old, ids, _ = run([paper, sheet])
        self.assertEqual(len(old), 1)
        overlap = dict(adapter, notes_links=adapter["notes_links"] + ["https://arxiv.org/abs/2601.01010"])
        self.assertEqual(len(resolve.reconcile([resolve.Resolver.public(old[0])], [overlap], ids)[0]), 1)
        rows, _ = resolve.reconcile([resolve.Resolver.public(old[0])], [adapter], ids)
        self.assertEqual(len(rows), 2)
        self.assertNotIn(hub, {x["url"] for x in rows[0]["links"]})
        self.assertEqual(rows[0]["repo"], "lab/firmbench")
        self.assertEqual(rows[1]["repo"], "tasks/demo-bench")
        self.assertEqual(link.Index(rows).match(adapter["name"], [hub]), (rows[1]["id"], "link"))
        self.assertEqual(resolve.reconcile(rows, [adapter], ids), (rows, {}))
        fresh, _, _ = run([paper, dict(sheet, _adapter=adapter)], ids=ids)
        self.assertEqual({r["id"]: r["repo"] for r in rows}, {r["id"]: r["repo"] for r in fresh})

        dataset = cand("hub-tasksdemo", "Demo Tasks", origin="harbor", links=[hub])
        old, ids, _ = run([paper, sheet, dataset])
        hub_id = ids["by_record"][dataset["rid"]]
        rows, _ = resolve.reconcile([resolve.Resolver.public(g) for g in old], [adapter], ids)
        self.assertEqual(len(rows), 2)
        self.assertEqual(ids["by_record"][sheet["rid"]], hub_id)
        self.assertEqual(link.Index(rows).match(adapter["name"], [hub]), (hub_id, "link"))
        fresh, _, _ = run([paper, dict(sheet, _adapter=adapter), dataset], ids=ids)
        self.assertEqual({r["id"]: r["repo"] for r in rows}, {r["id"]: r["repo"] for r in fresh})

    def test_two_papers_with_one_name_stay_apart(self):
        cs = [cand("arxiv-2610-18090", "AM-Bench: underspecification", origin="radar", authors=["A One"],
                   links=["https://arxiv.org/abs/2610.18090"], published="2026-10-13"),
              cand("arxiv-2610-24264", "AM-Bench: misalignment", origin="radar", authors=["B Two"],
                   links=["https://arxiv.org/abs/2610.24264"], published="2026-10-20"),
              cand("arxiv-2610-03564", "Companion paper", origin="radar", authors=["A One"],
                   links=["https://arxiv.org/abs/2610.03564"])]
        screen = {c["rid"]: bench(c["rid"], "AM-Bench") for c in cs}
        groups, _, _ = run(cs, screen)
        self.assertEqual(sorted(len(g["rids"]) for g in groups), [1, 2])      # shared author joins the companion

    def test_repo_and_its_paper_stay_together(self):
        cs = [cand("arxiv-2611-27734", "AutoOntologyBench: ...", origin="radar", links=["https://arxiv.org/abs/2611.27734"]),
              cand("r-1b72e2ed28", "VinyehShaw/AutoOntologyBench", origin="radar", links=["https://github.com/VinyehShaw/AutoOntologyBench"])]
        groups, _, _ = run(cs, {c["rid"]: bench(c["rid"], "AutoOntologyBench") for c in cs})
        self.assertEqual(len(groups), 1)


class Ids(unittest.TestCase):
    def test_permanent_ids(self):
        ids = {"next": 10, "merged": {},
               "by_key": {"swebench": "bp-000003"},                       # the first version keyed SWE-Bench++ as "swebench"
               "by_record": {"lb-sweatlastestwriting": "bp-000005", "hub-scaleaisweatlastw": "bp-000004",
                             "al-swebench": "bp-000003", "lb-swebench": "bp-000003", "lb-deepswe11": "bp-000007"}}
        cs = FAMILY + [cand("al-swebench", "SWE-Bench++", origin="adapter_list")]
        screen = dict(SCREEN, **{"al-swebench": bench("al-swebench", "SWE-Bench++")})
        groups, ids, res = run(cs, screen, ids)
        tw = by_name(groups, "SWE-Atlas Test Writing")
        self.assertEqual(tw["id"], "bp-000004")                            # the older id stays
        self.assertEqual(ids["merged"], {"bp-000005": "bp-000004"})
        self.assertEqual(by_name(groups, "SWE-Bench++")["id"], "bp-000003")  # holds the old lead record (Adapter List)
        swe = by_name(groups, "SWE-bench")
        self.assertNotEqual(swe["id"], "bp-000003")
        self.assertEqual(by_name(groups, "DeepSWE 1.1")["id"], "bp-000007")   # a child keeps its own id
        new = {g["id"] for g in groups} - {"bp-000003", "bp-000004", "bp-000007"}
        self.assertTrue(all(int(p.split("-")[1]) >= 10 for p in new))
        # A second run changes nothing.
        before = json.dumps(ids, sort_keys=True)
        groups2, ids2, res2 = run(cs, screen, json.loads(before))
        self.assertEqual({g["name"]: g["id"] for g in groups}, {g["name"]: g["id"] for g in groups2})
        self.assertEqual(json.dumps(ids2, sort_keys=True), before)
        self.assertEqual(res2.count["ids newly assigned"] + res2.count["ids merged"], 0)


    def test_missing_record_does_not_merge_ids(self):
        ids = {"next": 10, "merged": {}, "by_key": {"swebench": "bp-000003"},
               "by_record": {"al-swebench": "bp-000003", "lb-swebench": "bp-000003"}}
        cs = FAMILY + [cand("al-swebench", "SWE-Bench++", origin="adapter_list")]
        screen = dict(SCREEN, **{"al-swebench": bench("al-swebench", "SWE-Bench++")})
        groups, ids, _ = run(cs, screen, ids)
        swe_id = by_name(groups, "SWE-bench")["id"]
        # A day on which SWE-bench's only record is missing: SWE-Bench++ still matches the key
        # "swebench" by its old spelling rule, but must not retire SWE-bench's id.
        groups2, ids2, _ = run([c for c in cs if c["rid"] != "lb-swebench"], screen, json.loads(json.dumps(ids)))
        self.assertEqual(ids2["merged"], ids["merged"])
        self.assertEqual(by_name(groups2, "SWE-Bench++")["id"], "bp-000003")
        groups3, _, _ = run(cs, screen, ids2)
        self.assertEqual(by_name(groups3, "SWE-bench")["id"], swe_id)

    def test_papers_by_other_authors_are_not_versions(self):
        cs = [cand("arxiv-2609-12808", "K-Bench: one", origin="radar", authors=["A"], links=["https://arxiv.org/abs/2609.12808"]),
              cand("arxiv-2608-21601", "K-Bench 01: two", origin="radar", authors=["B"], links=["https://arxiv.org/abs/2608.21601"])]
        groups, _, _ = run(cs, {"arxiv-2609-12808": bench("arxiv-2609-12808", "K-Bench"),
                                "arxiv-2608-21601": bench("arxiv-2608-21601", "K-Bench 01")})
        self.assertTrue(all(g["parent"] is None for g in groups))


class FoundLinks(unittest.TestCase):
    def test_found_links_go_after_own_and_set_fields(self):
        cs = [cand("lb-swebench", "SWE-bench", links=["https://example.org/board.csv"], boards=["Benchmark Saturation"]),
              cand("lb-swebenchverified", "SWE-bench Verified", boards=["Benchmark Saturation"])]
        screen = {c["rid"]: bench(c["rid"], c["title"]) for c in cs}
        plain, ids, _ = run(cs, screen)
        swe = by_name(plain, "SWE-bench")
        self.assertIsNone(swe["arxiv"])
        found = {swe["id"]: [{"url": "https://arxiv.org/abs/2310.06770", "kind": "paper", "from": "radar catalog", "match": "m"},
                             {"url": "https://github.com/swe-bench/swe-bench", "kind": "code", "from": "radar catalog", "match": "m"},
                             {"url": "https://example.org/board.csv", "kind": "web", "from": "project page", "match": "m"}]}
        res = resolve.Resolver(copy.deepcopy(cs), screen, json.loads(json.dumps(ids)), resolve.Keys({}),
                               {"parent": [], "separate": [], "name": {}}, found)
        groups = res.run()
        swe2 = by_name(groups, "SWE-bench")
        self.assertEqual(swe2["id"], swe["id"])
        self.assertEqual({g["name"]: (g["id"], g["parent"]) for g in groups}, {g["name"]: (g["id"], g["parent"]) for g in plain})
        self.assertEqual([l["url"] for l in swe2["links"]], [l["url"] for l in swe["links"]]
                         + ["https://arxiv.org/abs/2310.06770", "https://github.com/swe-bench/swe-bench"])   # own first, no duplicate
        self.assertEqual(swe2["links"][-1]["found"], "radar catalog")
        self.assertEqual((swe2["arxiv"], swe2["repo"]), ("2310.06770", "swe-bench/swe-bench"))
        self.assertIsNone(by_name(groups, "SWE-bench Verified")["arxiv"])      # a child is not given its parent's links
        self.assertEqual(res.count["benchmarks with found links"], 1)

    def test_load_found_reads_only_rows_with_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "found_links.jsonl"
            common.write_jsonl(path, [{"id": "bp-1", "links": [], "tried": []},
                                      {"id": "bp-2", "links": [{"url": "https://arxiv.org/abs/2401.00001", "kind": "paper"}]}])
            self.assertEqual(list(resolve.load_found(path)), ["bp-2"])
            self.assertEqual(resolve.load_found(Path(tmp) / "missing.jsonl"), {})


class Candidates(unittest.TestCase):
    def test_rules(self):
        agent = {"title": "A browser agent benchmark", "categories": ["benchmark"]}
        plain = {"title": "A dataset", "categories": ["benchmark"], "metrics": {"stars": 150}}
        quiet = {"title": "A dataset", "categories": ["benchmark"], "metrics": {"stars": 5}}
        self.assertEqual(resolve.passes_rules(agent), (True, False))
        self.assertEqual(resolve.passes_rules(plain), (True, True))
        self.assertEqual(resolve.passes_rules(quiet), (False, False))
        self.assertEqual(resolve.passes_rules({"title": "x", "categories": ["agentic", "evaluation"]}), (True, False))

    def test_build_and_record_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            snaps = Path(tmp) / "snapshots"
            snaps.mkdir()
            items = [
                {"source": "arXiv", "title": "FooBench: an agent benchmark for things", "url": "https://arxiv.org/abs/2611.00001",
                 "categories": ["benchmark"], "published_at": "2026-11-01T00:00:00Z", "artifact_urls": ["https://github.com/foo/bench"]},
                {"source": "GitHub", "title": "foo/bench", "url": "https://github.com/foo/bench", "categories": ["benchmark", "agentic"]},
                {"source": "GitHub", "title": "bar/agent-eval", "url": "https://github.com/bar/agent-eval", "categories": ["benchmark"]},
            ]
            (snaps / "2026-11-02.json").write_text(json.dumps({"evidence_items": items}))
            saved = {k: getattr(resolve, k) for k in ("SNAPSHOTS", "SOURCE_DIRS", "load_leaderboards", "load_model_cards", "load_hub", "load_adapter_rows")}
            try:
                resolve.SNAPSHOTS, resolve.SOURCE_DIRS = snaps, []
                resolve.load_leaderboards = lambda state: [{"name": "Foo Board", "source": LB, "url": "https://llm-stats.com/x", "description": "d", "released": None, "links": []}]
                resolve.load_model_cards = lambda state: []
                resolve.load_hub = lambda state: []
                resolve.load_adapter_rows = lambda state: [{"name": "Baz", "link": "", "description": "x", "domain": "", "mode": "agentic", "earlier": False}]
                seen = Counter()
                cs = resolve.build_candidates(resolve.Keys({}), set(), seen)
            finally:
                for k, v in saved.items():
                    setattr(resolve, k, v)
        rids = sorted(c["rid"] for c in cs)
        self.assertIn("arxiv-2611-00001", rids)                           # paper and its repo are one candidate
        self.assertIn("lb-fooboard", rids)
        self.assertIn("al-baz", rids)
        other = next(r for r in rids if r.startswith("r-"))
        self.assertEqual(other, resolve.record_hash(items[2]))
        self.assertEqual(seen["passed rules"], 3)
        self.assertEqual(next(c for c in cs if c["rid"] == "arxiv-2611-00001")["origin"], "radar")


class Seed(unittest.TestCase):
    def test_seed_is_idempotent_and_keeps_newer_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            labels, screen = Path(tmp) / "labels.jsonl", Path(tmp) / "screen.jsonl"
            rows = [
                {"id": "r-1", "prompt_version": 1, "model": "haiku", "bench": True, "agentic": True, "why": "w", "name": "A", "cls": 9, "sub": None, "mm": False},
                {"id": "r-2", "prompt_version": 1, "model": "haiku", "bench": True, "agentic": False, "why": "w"},
                {"id": "r-3", "prompt_version": 2, "model": "m", "bench": False, "why": "no"},
                {"id": "r-3", "prompt_version": 2, "model": "m", "bench": True, "why": "yes", "name": "C", "mode": "non", "cls": 3, "sub": None, "mm": True},
                {"id": "r-4", "prompt_version": 2, "model": "m", "bench": False, "why": "no"},
            ]
            labels.write_text("".join(json.dumps(r) + "\n" for r in rows))
            newer = {"id": "r-4", "bench": True, "why": "api", "name": "D", "mode": "agentic", "area": 1, "sub": "Other", "mm": False,
                     "judged_by": {"backend": "api", "model": "x", "prompt": "screen-1"}, "judged_at": "2026-12-05"}
            common.write_jsonl(screen, [newer])
            first = resolve.seed_screen(labels, screen)
            text = screen.read_text()
            second = resolve.seed_screen(labels, screen)
            self.assertEqual(text, screen.read_text())
            self.assertEqual(second["added"] + second["updated"], 0)
            out = common.by_id(common.read_jsonl(screen))
            self.assertEqual(out["r-1"]["area"], 10)                        # v1 class 9 is now 10
            self.assertEqual(out["r-1"]["judged_by"], {"backend": "legacy", "model": "haiku", "prompt": "legacy-1"})
            self.assertNotIn("r-2", out)                                    # v1 non-agentic benchmark: asked again
            self.assertEqual(out["r-3"]["name"], "C")                       # latest row wins
            self.assertEqual(out["r-4"]["judged_by"]["backend"], "api")     # newer row kept
            self.assertEqual(first["kept newer rows"], 1)


if __name__ == "__main__":
    unittest.main()
