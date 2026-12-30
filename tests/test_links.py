"""Tests for bp/links.py: name and variant matching, the arXiv title rule, the 14-day hold,
keeping earlier finds. No network."""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bp import common, links as L  # noqa: E402


def bench(bid, name, links=(), aliases=(), parent=None, published=None):
    return {"id": bid, "key": common.norm(name), "name": name, "aliases": list(aliases), "parent": parent,
            "links": [{"url": u, "kind": "leaderboard" if "llm-stats" in u else "web"} for u in links],
            "arxiv": None, "repo": None, "hf_dataset": None, "published": published}


SIGNALS = {"records": {
    "lib_humaneval": {"artifacts": ["arxiv:2107.03374", "gh:openai/human-eval"], "llm_stats_ids": ["humaneval", "humaneval+"]},
    "catalog_hep": {"artifacts": ["arxiv:2305.01210"], "llm_stats_ids": ["humaneval+", "humaneval-plus"]},
    "catalog_mbpp": {"artifacts": ["arxiv:2108.07732"], "llm_stats_ids": ["mbpp", "mbpp+"]},
    "catalog_mbppplus": {"artifacts": ["arxiv:2305.01210", "gh:evalplus/evalplus"], "llm_stats_ids": ["mbpp+", "mbpp-plus"]},
    "bm_livecodebench_x": {"artifacts": ["arxiv:2403.07974", "arxiv:2608.00355", "gh:someone/other"], "llm_stats_ids": ["livecodebench"]},
    "lib_swe_bench": {"artifacts": ["arxiv:2310.06770", "gh:swe-bench/swe-bench"], "llm_stats_ids": []},
    "lib_swe_bench_pro": {"artifacts": ["arxiv:2509.16941"], "llm_stats_ids": []},
}}
IDENTITY = {"equivalent": [{"group_id": "ifeval", "members": ["llm-stats:ifeval", "opencompass:1136"],
                            "anchors": ["arxiv:2311.07911", "gh:google-research/google-research"]}],
            "variants": [{"of": "llm-stats:mbpp", "key": "llm-stats:mbpp-plus", "anchors": ["arxiv:9999.99999"]}]}


def urls(found):
    return sorted(x["url"] for x in found)


class Names(unittest.TestCase):
    def test_common_name_uses_a_single_attributed_paper_title(self):
        b = dict(bench("one", "CAT"), rids=["a"])
        titles = {"a": "CAT: An evaluation of spatial reasoning", "b": "CAT: An evaluation of assistants"}
        self.assertEqual(L.paper_query(b, titles), titles["a"])
        self.assertIsNone(L.paper_query(b, {"a": "Evaluating agents on CAT"}))
        self.assertIsNone(L.paper_query(dict(b, rids=["a", "b"]), titles))

    def test_plus_is_not_the_base(self):
        self.assertNotEqual(L.key("MBPP+"), L.key("MBPP"))
        self.assertEqual(L.key("MBPP+"), L.key("MBPP Plus"))
        self.assertEqual(L.key("SWE Atlas"), L.key("swe-atlas"))

    def test_distinctive(self):
        for name in ("OSWorld", "SWE-bench", "WMT23", "Humanity's Last Exam", "MBPP+"):
            self.assertTrue(L.distinctive(name), name)
        for name in ("GAIA", "BBH", "Aider", "Spider", "terminal", "IF"):
            self.assertFalse(L.distinctive(name), name)

    def test_repo_name_similarity(self):
        self.assertTrue(L.similar(L.key("SPIN-Bench"), "spinbench"))
        self.assertTrue(L.similar(L.key("PrincipalBench v2"), "Principal-Bench"))
        self.assertFalse(L.similar(L.key("SWE-Bench Multimodal"), "SWE-bench"))
        self.assertFalse(L.similar(L.key("ADE-bench"), "dbt-core"))


class RadarMatching(unittest.TestCase):
    def setUp(self):
        self.radar = L.Radar(SIGNALS, IDENTITY, [], [])

    def look(self, b):
        return [x["url"] for x in self.radar.lookup(b, [])]

    def test_variant_gets_its_own_record(self):
        mbppplus = bench("bp-1", "MBPP+", ["https://llm-stats.com/benchmarks/mbpp-plus", "https://llm-stats.com/benchmarks/mbpp",
                                           "https://llm-stats.com/benchmarks/mbpp+"])
        got = self.look(mbppplus)
        self.assertIn("https://arxiv.org/abs/2305.01210", got)
        self.assertNotIn("https://arxiv.org/abs/2108.07732", got)

    def test_group_holding_the_base_listing_does_not_get_the_base_paper(self):
        hep = bench("bp-2", "HumanEval+", ["https://llm-stats.com/benchmarks/humaneval", "https://llm-stats.com/benchmarks/humaneval+"])
        got = self.look(hep)
        self.assertEqual(got, ["https://arxiv.org/abs/2305.01210"])

    def test_base_gets_the_base_paper(self):
        mbpp = bench("bp-3", "MBPP", ["https://llm-stats.com/benchmarks/mbpp"])
        self.assertEqual(self.look(mbpp), ["https://arxiv.org/abs/2108.07732"])

    def test_identity_group_wins_and_monorepos_are_dropped(self):
        got = self.look(bench("bp-4", "IFEval", ["https://llm-stats.com/benchmarks/ifeval"]))
        self.assertEqual(got, ["https://arxiv.org/abs/2311.07911"])

    def test_record_with_two_papers_is_not_used(self):
        self.assertEqual(self.look(bench("bp-5", "LiveCodeBench", ["https://llm-stats.com/benchmarks/livecodebench"])), [])

    def test_verified_does_not_get_pro(self):
        self.assertEqual(self.look(bench("bp-6", "SWE-bench Verified")), [])
        self.assertIn("https://arxiv.org/abs/2310.06770", self.look(bench("bp-7", "SWE-bench")))
        self.assertEqual(self.look(bench("bp-8", "SWE-Bench Pro")), ["https://arxiv.org/abs/2509.16941"])

    def test_catalogue_row_needs_a_title_that_introduces_the_name(self):
        rows = [{"benchmark_id": "a", "name": "SpreadsheetBench", "aliases": "[]", "relation": "introduces",
                 "paper_url": "https://arxiv.org/abs/2606.29955", "repo_url": "", "dataset_url": "", "origin_record_id": "",
                 "extra_json": json.dumps({"paperTitle": "SpreadsheetBench 2: Evaluating Agents"})},
                {"benchmark_id": "b", "name": "DiscoverPhysics", "aliases": "[]", "relation": "introduces",
                 "paper_url": "https://arxiv.org/abs/2605.26087", "repo_url": "", "dataset_url": "", "origin_record_id": "",
                 "extra_json": json.dumps({"paperTitle": "DiscoverPhysics: Benchmarking LLMs"})},
                {"benchmark_id": "c", "name": "WorkBench", "aliases": "[]", "relation": "extends",
                 "paper_url": "https://arxiv.org/abs/2606.13715", "repo_url": "", "dataset_url": "", "origin_record_id": "",
                 "extra_json": json.dumps({"paperTitle": "WorkBench: Revisited"})}]
        radar = L.Radar(None, None, rows, [])
        self.assertEqual([x["url"] for x in radar.lookup(bench("bp-9", "SpreadsheetBench"), [])], [])
        self.assertEqual([x["url"] for x in radar.lookup(bench("bp-10", "DiscoverPhysics"), [])], ["https://arxiv.org/abs/2605.26087"])
        self.assertEqual([x["url"] for x in radar.lookup(bench("bp-11", "WorkBench"), [])], [])


class PaperChecks(unittest.TestCase):
    def test_named_version_is_rejected(self):
        b = bench("bp-1", "RewardBench")
        self.assertFalse(L.paper_ok(b, {"title": "RewardBench 2: Advancing Reward Model Evaluation", "abstract": "RewardBench 2 ..."}))
        self.assertTrue(L.paper_ok(b, {"title": "RewardBench: Evaluating Reward Models", "abstract": ""}))
        self.assertFalse(L.paper_ok(b, {"title": "Something else entirely", "abstract": "no name here"}))

    def test_failed_paper_drops_its_row(self):
        b = bench("bp-1", "RewardBench")
        cands = [{"url": "https://arxiv.org/abs/2506.01937", "match": "m", "_verify": True, "_group": "oc:1"},
                 {"url": "https://github.com/allenai/reward-bench", "match": "m", "_verify": True, "_group": "oc:1"}]
        papers = {"2506.01937": {"id": "2506.01937", "title": "RewardBench 2: Advancing", "abstract": "RewardBench 2"}}
        self.assertEqual(L.finish(cands, L.RADAR, b, papers), [])


class TitleRule(unittest.TestCase):
    ACCEPT = [
        ("SWE-bench", "SWE-bench: Can Language Models Resolve Real-World GitHub Issues?"),
        ("Humanity's Last Exam", "Humanity's Last Exam"),
        ("OSWorld", "OSWorld: Benchmarking Multimodal Agents for Open-Ended Tasks"),
        ("Belebele", "The Belebele Benchmark: a Parallel Reading Comprehension Dataset"),
        ("FooBench", "Scaling evaluation: the FooBench benchmark"),
        ("FooBench", "FooBench, a suite for agents"),
    ]
    REJECT = [
        ("SWE-bench", "SWE-bench Multimodal: Do AI Systems Generalize?"),
        ("SWE-bench", "SWE-bench+: Enhanced Coding Benchmark"),
        ("SWE-bench", "SWE-bench Goes Live!"),
        ("SWE-bench", "Multi-SWE-bench: A Multilingual Benchmark"),
        ("SWE-bench Verified", "SWE-bench Pro: Can AI Agents Solve Long-Horizon Tasks?"),
        ("MBPP", "MBPP+: x"),
        ("ToolBench", "Evaluating agents on ToolBench, WebShop and ALFWorld"),
        ("VitaBench", "VitaBench 2.0: Evaluating Personalized Agents"),
    ]

    def test_accept(self):
        for name, title in self.ACCEPT:
            self.assertTrue(L.title_introduces(name, title), (name, title))

    def test_reject(self):
        for name, title in self.REJECT:
            self.assertFalse(L.title_introduces(name, title), (name, title))

    def test_choose_one(self):
        papers = [{"id": "2310.06770", "title": "SWE-bench: Can Language Models Resolve Real-World GitHub Issues?", "published": "2023-10-10"},
                  {"id": "2404.00001", "title": "SWE-bench Goes Live!", "published": "2024-04-01"},
                  {"id": "2410.00002", "title": "SWE-bench Multimodal: Visual Issues", "published": "2024-10-01"}]
        paper, _ = L.choose_paper("SWE-bench", papers)
        self.assertEqual(paper["id"], "2310.06770")

    def test_two_papers_with_the_name_is_nothing(self):
        papers = [{"id": "2001.00001", "title": "VIBE: Video Inference for Human Body Pose", "published": "2020-01-01"},
                  {"id": "2608.03810", "title": "VIBE: A VAD-Informed Benchmark", "published": "2026-08-04"}]
        self.assertIsNone(L.choose_paper("VIBE", papers)[0])

    def test_paper_much_newer_than_the_benchmark_is_not_it(self):
        papers = [{"id": "2607.19910", "title": "MV-Bench: Multi-View Interfaces", "published": "2026-07-22"}]
        self.assertIsNone(L.choose_paper("MV-Bench", papers, published="2023-11-01")[0])
        self.assertIsNotNone(L.choose_paper("MV-Bench", papers)[0])


class Pages(unittest.TestCase):
    def test_footer_repo_and_many_papers_are_not_taken(self):
        b = bench("bp-1", "ADE-bench")
        html = ('<a href="https://github.com/dbt-labs/dbt-core">dbt</a> <a href="https://arxiv.org/abs/2401.00001">a</a>'
                '<a href="https://arxiv.org/abs/2401.00002">b</a>')
        self.assertEqual(L.page_links(b, html), [])

    def test_own_repo_and_single_paper(self):
        b = bench("bp-2", "SPIN-Bench")
        html = ('<a href="https://github.com/spinbench/spinbench.">code</a> <a href="https://github.com/zenodo/zenodo-rdm">x</a>'
                ' <a href="https://arxiv.org/abs/2503.12349">paper</a>')
        got = L.page_links(b, html)
        self.assertEqual(urls(got), ["https://arxiv.org/abs/2503.12349", "https://github.com/spinbench/spinbench"])


class Stage(unittest.TestCase):
    """main() on a small state directory, with Radar and arXiv stubbed out."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        common.write_jsonl(self.state / "benchmarks.jsonl", [
            bench("bp-001", "Fresh Bench"),
            bench("bp-002", "OldFound Bench"),
            bench("bp-003", "Brandnew Bench"),
            bench("bp-004", "Child Bench", parent="bp-003"),
            dict(bench("bp-005", "Has Paper"), links=[{"url": "https://arxiv.org/abs/2401.00001", "kind": "paper"}]),
        ])
        today = common.today()
        self.long_ago = (today - dt.timedelta(days=20)).isoformat()
        common.write_jsonl(self.state / "found_links.jsonl", [
            {"id": "bp-001", "checked": (today - dt.timedelta(days=3)).isoformat(), "links": [], "tried": list(L.SOURCES)},
            {"id": "bp-002", "checked": self.long_ago, "tried": list(L.SOURCES),
             "links": [{"url": "https://arxiv.org/abs/2501.00002", "kind": "paper", "from": L.SEARCH, "match": "m"}]},
        ])
        self.searched = []
        test = self

        def search_title(self_, name):
            test.searched.append(name)
            return [], 0
        self.patches = [mock.patch.object(L.Radar, "load", classmethod(lambda cls: cls(None, None, [], []))),
                        mock.patch.object(L.Arxiv, "search_title", search_title),
                        mock.patch.object(L.Arxiv, "papers", lambda self_, ids: {}),
                        mock.patch.object(L, "ARXIV_PAUSE", 0),
                        mock.patch.object(L, "PAPER_LIMIT", 0)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def run_stage(self, *args):
        with mock.patch("sys.stdout"):
            code = L.main(["--state-dir", str(self.state), *args])
        return code, common.by_id(common.read_jsonl(self.state / "found_links.jsonl"))

    def test_hold_search_and_keep(self):
        code, rows = self.run_stage()
        self.assertEqual(code, 0)
        # Looked at 3 days ago and found nothing: not searched again within 14 days.
        self.assertNotIn("Fresh Bench", self.searched)
        self.assertEqual(rows["bp-001"]["tried"], list(L.SOURCES))
        # New: looked up and searched; a child and a benchmark with a paper are not.
        self.assertIn("Brandnew Bench", self.searched)
        self.assertNotIn("bp-004", rows)
        self.assertNotIn("bp-005", rows)
        self.assertEqual(rows["bp-003"]["links"], [])
        self.assertIn(L.SEARCH, rows["bp-003"]["tried"])
        # Due again after 20 days, nothing found this time: the earlier link stays.
        self.assertIn("OldFound Bench", self.searched)
        self.assertEqual([l["url"] for l in rows["bp-002"]["links"]], ["https://arxiv.org/abs/2501.00002"])
        self.assertIn("last_attempt", rows["bp-002"])
        # ... and the failed attempt counts as a look: it is not due again the next day.
        self.searched.clear()
        self.run_stage()
        self.assertEqual(self.searched, [])

    def test_search_takes_only_an_ai_evaluation_paper(self):
        answers = {"Brandnew Bench": [{"id": "1312.0984", "title": "Brandnew Bench: Topology Authentication in RPL",
                                       "abstract": "We evaluate routing.", "published": "2013-12-01", "category": "cs.NI"}],
                   "OldFound Bench": [], "Fresh Bench": []}
        with mock.patch.object(L.Arxiv, "search_title", lambda self_, name: (answers.get(name, []), 1)):
            _, rows = self.run_stage()
        self.assertEqual(rows["bp-003"]["links"], [])
        answers["Brandnew Bench"][0].update(category="cs.CL", abstract="A benchmark for language models.")
        common.write_jsonl(self.state / "found_links.jsonl", [])
        with mock.patch.object(L.Arxiv, "search_title", lambda self_, name: (answers.get(name, []), 1)):
            _, rows = self.run_stage()
        self.assertEqual([l["url"] for l in rows["bp-003"]["links"]], ["https://arxiv.org/abs/1312.0984"])

    def test_acronym_requires_the_attributed_paper(self):
        title = "CAT: An evaluation of spatial reasoning"
        source = self.state / "source.jsonl"
        common.write_jsonl(source, [{"rid": "one", "title": title, "links": [{"kind": "paper"}]}])
        common.write_jsonl(self.state / "benchmarks.jsonl", [dict(bench("bp-010", "CAT"), rids=["one"])])
        paper = {"id": "2501.00001", "category": "cs.AI", "title": "CAT: An evaluation of assistants"}
        with mock.patch.object(L.resolve, "candidate_file", return_value=source), \
                mock.patch.object(L.Arxiv, "search_title", return_value=([paper], 1)) as search:
            _, rows = self.run_stage()
            search.assert_called_once_with(L.search_name(title))
            self.assertEqual(rows["bp-010"]["links"], [])
            paper["title"] = title
            common.write_jsonl(self.state / "found_links.jsonl", [])
            _, rows = self.run_stage()
            self.assertEqual(urls(rows["bp-010"]["links"]), ["https://arxiv.org/abs/2501.00001"])

    def test_search_cap_leaves_the_rest_for_later(self):
        code, rows = self.run_stage("--search-limit", "0")
        self.assertEqual(self.searched, [])
        self.assertNotIn(L.SEARCH, rows["bp-003"]["tried"])
        self.run_stage()
        self.assertIn("Brandnew Bench", self.searched)


class Combine(unittest.TestCase):
    def test_keep_good(self):
        prev = {"id": "bp-1", "checked": "2026-01-01", "tried": [L.RADAR],
                "links": [{"url": "https://github.com/a/b", "kind": "code", "from": L.PAGE, "match": "m"}]}
        new = {"id": "bp-1", "checked": "2026-12-05", "tried": [L.RADAR, L.SEARCH], "links": []}
        row = L.combine(prev, new, "2026-11-21")
        self.assertEqual(row["links"], prev["links"])
        self.assertIn("last_attempt", row)
        self.assertIn(L.SEARCH, row["tried"])

    def test_new_find_keeps_other_kinds(self):
        prev = {"id": "bp-1", "checked": "2026-01-01", "tried": [],
                "links": [{"url": "https://github.com/a/b", "kind": "code", "from": L.PAGE, "match": "m"}]}
        new = {"id": "bp-1", "checked": "2026-12-05", "tried": [L.SEARCH],
               "links": [{"url": "https://arxiv.org/abs/2401.00001", "kind": "paper", "from": L.SEARCH, "match": "m"}]}
        row = L.combine(prev, new, "2026-11-21")
        self.assertEqual(urls(row["links"]), ["https://arxiv.org/abs/2401.00001", "https://github.com/a/b"])


# ------------------------------------------------------------------ sources 6 and 7: the paper's own links

PAPER_HTML = """<html><body><article>
<h1 class="ltx_title ltx_title_document">WidgetBench: A Benchmark</h1>
<div class="ltx_authors">Ann Lee, Bob Stone<span class="ltx_note ltx_role_footnote">Project: <a href="https://github.com/acme-lab/widget-tools">here</a></span></div>
<div class="ltx_abstract"><p>We present WidgetBench.</p></div>
<section class="ltx_section" id="S1"><h2>1 Introduction</h2>
<p>We compare with ReAct (<a href="https://github.com/ysymyth/ReAct">code</a>) and use
<a href="https://github.com/vllm-project/vllm">vLLM</a>.</p>
<p>Our code and data are publicly available.<span class="ltx_note">1 <a href="https://github.com/acme-lab/wb-release">https://github.com/acme-lab/wb-release</a></span></p>
<p>Scores go to <a href="https://github.com/evaleval/benchmark-saturation">a tracker</a>.</p>
</section>
<section class="ltx_bibliography"><a href="https://github.com/widgetbench/widgetbench-old">ref</a></section>
<section class="ltx_appendix"><p>See <a href="https://huggingface.co/datasets/acme/WidgetBench">the data</a>.</p></section>
</article>
<footer><a href="https://github.com/arXiv/html_feedback/issues">report</a></footer></body></html>"""


def pbench(bid="bp-100", name="WidgetBench", **kw):
    return dict(bench(bid, name), arxiv="2601.00001", **kw)


class PaperLinkRules(unittest.TestCase):
    def test_name_match_is_strict(self):
        self.assertTrue(L.name_match(L.key("SWE-bench"), "SWE-bench"))
        self.assertTrue(L.name_match(L.key("MedXpertQA"), "MedXpertQA-bench"))
        self.assertTrue(L.name_match(L.key("IFBench"), "IFBench_test"))
        for other in ("SWE-bench_Lite", "Multi-SWE-bench", "SWT-bench", "SWE-bench-2"):
            self.assertFalse(L.name_match(L.key("SWE-bench"), other), other)
        self.assertFalse(L.name_match(L.key("PIQA"), "piqa-eval"))      # short names: exact only
        self.assertTrue(L.name_match(L.key("PIQA"), "piqa"))
        self.assertFalse(L.name_match(L.key("MBPP"), "mbpp-plus"))

    def test_html_anchors_regions(self):
        got = {a["url"]: a for a in L.html_anchors(PAPER_HTML)}
        self.assertEqual(got["https://github.com/acme-lab/widget-tools"]["where"], "front")
        self.assertEqual(got["https://github.com/ysymyth/ReAct"]["where"], "body")
        self.assertEqual(got["https://github.com/widgetbench/widgetbench-old"]["where"], "bib")
        self.assertEqual(got["https://huggingface.co/datasets/acme/WidgetBench"]["where"], "body")   # appendix after the references
        self.assertNotIn("https://github.com/arXiv/html_feedback/issues", got)                       # arXiv's own footer
        self.assertIn("publicly available", got["https://github.com/acme-lab/wb-release"]["context"])

    def test_text_anchors_front_and_body(self):
        text = ("WidgetBench\nAnn Lee\nCode: https://github.com/acme/wb\nAbstract ...\n1 Introduction\n"
                "Baselines from github.com/other/tool. Our dataset is released at https://huggingface.co/datasets/acme/wb.")
        got = {a["url"]: a["where"] for a in L.text_anchors(text)}
        self.assertEqual(got, {"https://github.com/acme/wb": "front", "https://github.com/other/tool": "body",
                               "https://huggingface.co/datasets/acme/wb": "body"})

    def finds(self, b, anchors=(), hf=None, sets=(), abstract=None, trusted=True, taken=None, need=("code", "data"), check=None):
        return {l["kind"]: l for l in L.paper_finds(b, set(need), hf, list(sets), abstract, list(anchors), trusted,
                                                     taken or {}, check)}

    def test_named_link_in_paper_beats_everything(self):
        got = self.finds(pbench(), L.html_anchors(PAPER_HTML))
        self.assertEqual(got["data"]["url"], "https://huggingface.co/datasets/acme/WidgetBench")
        self.assertEqual(got["data"]["from"], L.PAPER_LINKS)
        self.assertIn("named like the benchmark", got["data"]["match"])
        # The one on the first page wins over the release sentence; baselines and the tracker never.
        self.assertEqual(got["code"]["url"], "https://github.com/acme-lab/widget-tools")

    def test_release_sentence_and_untrusted_paper(self):
        anchors = [a for a in L.html_anchors(PAPER_HTML) if a["where"] != "front"]
        got = self.finds(pbench(), anchors, need=("code",))
        self.assertEqual(got["code"]["url"], "https://github.com/acme-lab/wb-release")
        self.assertIn("release", got["code"]["match"])
        # A paper that may not be this benchmark's (another benchmark has it, or it does not carry the
        # name): only links named like the benchmark.
        self.assertEqual(self.finds(pbench(), anchors, need=("code",), trusted=False), {})

    def test_two_release_sentences_is_nothing(self):
        anchors = [{"url": "https://github.com/a/one", "where": "body", "context": "Our code is available at"},
                   {"url": "https://github.com/b/two", "where": "body", "context": "Our data are released at"}]
        self.assertEqual(self.finds(pbench(), anchors, need=("code",)), {})

    def test_hf_repo(self):
        hf = {"title": "WidgetBench: A Benchmark", "githubRepo": "https://github.com/acme/widgets", "githubRepoAddedBy": "user"}
        got = self.finds(pbench(), hf=hf, need=("code",))
        self.assertEqual((got["code"]["url"], got["code"]["from"]), ("https://github.com/acme/widgets", L.HF_PAPER))
        # Shared and aggregator repositories are never a benchmark's own.
        for repo in ("https://github.com/openai/simple-evals", "https://github.com/evaleval/benchmark-saturation"):
            self.assertEqual(self.finds(pbench(), hf=dict(hf, githubRepo=repo), need=("code",)), {})
        # Guessed by HF: only when the paper links it too, or it is named like the benchmark.
        auto = dict(hf, githubRepoAddedBy="auto")
        self.assertEqual(self.finds(pbench(), hf=auto, need=("code",)), {})
        linked = [{"url": "https://github.com/acme/widgets", "where": "body", "context": ""}]
        self.assertIn("code", self.finds(pbench(), linked, hf=auto, need=("code",)))
        named = dict(auto, githubRepo="https://github.com/someone/WidgetBench")
        self.assertEqual(self.finds(pbench(), hf=named, need=("code",))["code"]["url"], "https://github.com/someone/WidgetBench")

    def test_check_rejects_and_the_next_candidate_is_tried(self):
        hf = {"githubRepo": "https://github.com/fork/WidgetBench", "githubRepoAddedBy": "auto"}
        anchors = [{"url": "https://github.com/acme/tools", "where": "front", "context": ""}]
        check = lambda kind, ident, strict: None if ident.startswith("fork/") else ident.upper()
        got = self.finds(pbench(), anchors, hf=hf, need=("code",), check=check)
        self.assertEqual(got["code"]["url"], "https://github.com/ACME/TOOLS")

    def test_a_renamed_repository_is_checked_under_its_new_name(self):
        hf = {"title": "WidgetBench", "githubRepo": "https://github.com/openai/preparedness", "githubRepoAddedBy": "user"}
        check = lambda kind, ident, strict: "openai/frontier-evals"
        self.assertEqual(self.finds(pbench(), hf=hf, need=("code",), check=check), {})

    def test_link_of_another_benchmark_is_not_taken(self):
        anchors = [{"url": "https://github.com/princeton-nlp/SWE-bench", "where": "front", "context": ""}]
        self.assertEqual(self.finds(pbench(), anchors, taken={"princeton-nlp/swe-bench": "bp-001"}, need=("code",)), {})
        # ... unless it carries exactly this benchmark's name (a subset listed the base's repository).
        b = pbench(name="SWE-bench")
        self.assertIn("code", self.finds(b, anchors, taken={"princeton-nlp/swe-bench": "bp-001"}, need=("code",)))

    def test_cited_datasets_need_the_papers_people(self):
        hf = {"githubRepo": "https://github.com/TsinghuaC3I/WidgetBench", "githubRepoAddedBy": "user",
              "authors": [{"name": "Ann Lee", "user": {"user": "annlee"}}, {"name": "Bob Stone"}]}
        sets = [{"id": "Voxel51/WidgetBench", "downloads": 900}, {"id": "TsinghuaC3I/WidgetBench", "downloads": 100},
                {"id": "nielsr/widgetbench", "downloads": 50}]
        got = self.finds(pbench(), hf=hf, sets=sets, need=("data",))
        self.assertEqual(got["data"]["url"], "https://huggingface.co/datasets/TsinghuaC3I/WidgetBench")
        # Only copies by others: nothing.
        self.assertEqual(self.finds(pbench(), hf={}, sets=sets[:1] + sets[2:], need=("data",)), {})
        # An author's account, by name ("bstone" for Bob Stone); an owner named like the benchmark.
        self.assertIn("data", self.finds(pbench(), hf=hf, sets=[{"id": "bstone/WidgetBench-data"}], need=("data",)))
        self.assertIn("data", self.finds(pbench(), hf={}, sets=[{"id": "widgetbench/data"}], need=("data",)))

    def test_variants_and_training_sets_are_not_taken(self):
        b = pbench(name="Global-MMLU")
        anchors = [{"url": "https://huggingface.co/datasets/CohereLabs/Global-MMLU-Lite", "where": "front", "context": ""}]
        self.assertEqual(self.finds(b, anchors, need=("data",)), {})
        self.assertTrue(L.variant_of([L.key("MMLU-Redux")], "mmlu-redux-2.0"))
        self.assertTrue(L.variant_of([L.key("SWE-bench")], "Multi-SWE-bench"))
        self.assertFalse(L.variant_of([L.key("VisSearch-Bench")], "VisSearch-Bench-v1"))     # the first version is the benchmark
        self.assertFalse(L.variant_of([L.key("SWE-bench")], "SWE-bench"))
        b = pbench(name="Mind2Act World")
        sets = [{"id": "Mind2Act-World/mind2act-train", "downloads": 50}, {"id": "Mind2Act-World/Mind2Act-Mini-Assets", "downloads": 9},
                {"id": "Mind2Act-World/mind2act-world-tasks", "downloads": 5}]
        self.assertEqual(self.finds(b, sets=sets, need=("data",))["data"]["url"],
                         "https://huggingface.co/datasets/Mind2Act-World/mind2act-world-tasks")
        self.assertEqual(self.finds(b, sets=sets[:2], need=("data",)), {})

    def test_abstract_and_comments(self):
        body = (b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry>'
                b'<id>http://arxiv.org/abs/2601.00001v2</id><title>WidgetBench</title>'
                b'<summary>We present WidgetBench. Code: https://github.com/acme/widgets.</summary>'
                b'<arxiv:comment>Data at huggingface.co/datasets/acme/wdata</arxiv:comment></entry></feed>')
        entry = L.parse_abstracts(body)["2601.00001"]
        got = self.finds(pbench(), abstract=entry)
        self.assertEqual(got["code"]["url"], "https://github.com/acme/widgets")
        self.assertEqual(got["data"]["url"], "https://huggingface.co/datasets/acme/wdata")


class FakeReader:
    """PaperReader without the network."""
    def __init__(self, hf=None, fail=()):
        self.hf, self.read, self.fail = hf or {}, [], set(fail)
        self.calls, self.failed = Counter(), Counter()
        self.misses, self.missed = 0, set()

    def abstracts(self, ids):
        return {i: {"title": "", "summary": "", "comment": ""} for i in ids}

    def hf_paper(self, arxiv):
        self.read.append(arxiv)
        if arxiv in self.fail:
            self.misses += 1
            self.missed.add(arxiv)
            return None
        return self.hf.get(arxiv)

    def hf_datasets(self, arxiv):
        return []

    def paper_anchors(self, arxiv):
        return [], "nothing"

    def checker(self, bench, arxiv):
        return lambda kind, ident, strict: ident


class PaperStage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.benches = [
            pbench("bp-201", "Alpha Bench"),
            dict(pbench("bp-202", "Beta Bench", repo="beta/beta-bench"),                 # has code: data only
                 links=[{"url": "https://github.com/beta/beta-bench", "kind": "code"}]),
            dict(pbench("bp-203", "Gamma Bench", repo="g/g", hf_dataset="g/g"),          # has both: not read
                 links=[{"url": "https://github.com/g/g", "kind": "code"}, {"url": "https://huggingface.co/datasets/g/g", "kind": "data"}]),
            dict(pbench("bp-204", "Delta Bench"), arxiv=None),                           # no paper
            pbench("bp-205", "Child Bench", parent="bp-201"),
        ]
        for i, b in enumerate(self.benches):
            if b.get("arxiv"):
                b["arxiv"] = f"2601.0000{i}"
        self.out = self.state / "found_links.jsonl"
        common.write_jsonl(self.out, [{"id": "bp-201", "checked": "2026-01-01", "tried": [L.RADAR],
                                       "links": [{"url": "https://huggingface.co/datasets/x/alpha", "kind": "data",
                                                  "from": L.RADAR, "match": "m"}]}])
        self.hf = {"2601.00000": {"title": "Alpha Bench", "githubRepo": "https://github.com/a/AlphaBench", "githubRepoAddedBy": "user"},
                   "2601.00001": {"title": "Beta Bench", "githubRepo": "https://github.com/b/other", "githubRepoAddedBy": "user"}}

    def tearDown(self):
        self.tmp.cleanup()

    def run_papers(self, limit=10, order=None):
        reader = FakeReader(self.hf)
        with mock.patch("sys.stdout"):
            res = L.run_papers(self.benches, self.out, limit, order, reader)
        return res, reader, common.by_id(common.read_jsonl(self.out))

    def test_order_limit_resume_and_keep(self):
        res, reader, rows = self.run_papers(limit=1, order=["bp-202", "bp-201"])
        self.assertEqual(reader.read, ["2601.00001"])                 # most important first, at most --limit
        self.assertEqual(res["due"], 2)
        self.assertEqual(rows["bp-202"]["links"], [])                 # has a repository: the HF one is not added
        self.assertEqual(rows["bp-202"]["paper_arxiv"], "2601.00001")
        self.assertEqual(rows["bp-202"]["tried"], list(L.PAPER_SOURCES))
        res, reader, rows = self.run_papers(limit=10, order=["bp-202", "bp-201"])
        self.assertEqual(reader.read, ["2601.00000"])                 # bp-202 is done: not read again
        links = {l["kind"]: l for l in rows["bp-201"]["links"]}
        self.assertEqual(links["data"]["from"], L.RADAR)              # an earlier find is never replaced
        self.assertEqual(links["code"]["url"], "https://github.com/a/AlphaBench")
        self.assertEqual(rows["bp-201"]["checked"], "2026-01-01")     # the name look-up's clock is untouched
        self.assertNotIn("bp-203", rows)
        self.assertNotIn("bp-205", rows)
        _, reader, _ = self.run_papers()
        self.assertEqual(reader.read, [])

    def test_a_find_from_the_paper_is_decided_again(self):
        self.run_papers(order=["bp-201"])
        # After resolve the find is among the benchmark's links, marked as found; a later read with a
        # better answer replaces it, a read that finds nothing keeps it.
        self.benches[0]["links"].append({"url": "https://github.com/a/AlphaBench", "kind": "code", "found": L.HF_PAPER})
        self.hf["2601.00000"]["githubRepo"] = "https://github.com/a/alpha-bench-official"
        with mock.patch("sys.stdout"):
            L.run_papers(self.benches, self.out, 10, None, FakeReader(self.hf), redo=True)
        rows = common.by_id(common.read_jsonl(self.out))
        self.assertEqual([l["url"] for l in rows["bp-201"]["links"] if l["kind"] == "code"], ["https://github.com/a/alpha-bench-official"])
        del self.hf["2601.00000"]
        rows = common.by_id(common.read_jsonl(self.out))
        rows["bp-201"]["paper_checked"] = "2026-01-01"          # due again after 30 days
        common.write_jsonl(self.out, list(rows.values()))
        with mock.patch("sys.stdout"):
            L.run_papers(self.benches, self.out, 10, None, FakeReader(self.hf))
        rows = common.by_id(common.read_jsonl(self.out))
        self.assertEqual([l["url"] for l in rows["bp-201"]["links"] if l["kind"] == "code"], ["https://github.com/a/alpha-bench-official"])
        # After a rule change (--paper-redo), a find the rules no longer make is withdrawn.
        with mock.patch("sys.stdout"):
            L.run_papers(self.benches, self.out, 10, None, FakeReader(self.hf), redo=True)
        rows = common.by_id(common.read_jsonl(self.out))
        self.assertEqual([l["url"] for l in rows["bp-201"]["links"] if l["kind"] == "code"], [])

    def test_a_failed_read_is_not_an_answer(self):
        self.run_papers(order=["bp-201"])
        # HF does not answer: nothing is withdrawn, and the benchmark stays due.
        with mock.patch("sys.stdout"):
            L.run_papers(self.benches, self.out, 10, None, FakeReader(self.hf, fail={"2601.00000"}), redo=True)
        rows = common.by_id(common.read_jsonl(self.out))
        self.assertEqual([l["url"] for l in rows["bp-201"]["links"] if l["kind"] == "code"], ["https://github.com/a/AlphaBench"])
        rows["bp-201"]["paper_checked"] = "2026-01-01"
        common.write_jsonl(self.out, list(rows.values()))
        with mock.patch("sys.stdout"):
            L.run_papers(self.benches, self.out, 10, None, FakeReader(self.hf, fail={"2601.00000"}))
        self.assertEqual(common.by_id(common.read_jsonl(self.out))["bp-201"]["paper_checked"], "2026-01-01")

    def test_checker(self):
        github = {"fork/spider": {"full_name": "fork/spider", "fork": True, "parent": {"full_name": "taoyds/spider"}},
                  "taoyds/spider": {"full_name": "taoyds/spider", "fork": False},
                  "fork/other": {"full_name": "fork/other", "fork": True, "parent": {"full_name": "x/unrelated"}},
                  "lm-sys/tool": {"full_name": "lm-sys/Tool", "fork": False, "description": "An open platform"},
                  "acme/wb": {"full_name": "acme/wb", "fork": False, "description": None}}
        readmes = {"lm-sys/Tool": "# Tool\n| Demo | Discord |\n" + "x " * 400 + "We also ship Spider.",
                   "acme/wb": "[![badge](https://img.shields.io/x.svg)](https://x)\n# Spider: a benchmark"}

        def http_json(url, headers=None):
            ident = url.split("/repos/")[1]
            if ident not in github:
                raise common.FetchError(url, 404, "Not Found")
            return github[ident]

        def fetch_text(url, **kw):
            ident = "/".join(url.split("githubusercontent.com/")[1].split("/")[:2])
            if ident in readmes and url.endswith("README.md"):
                return readmes[ident]
            raise common.FetchError(url, 404, "Not Found")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(L, "http_json", http_json), \
                mock.patch.object(common, "fetch_text", fetch_text):
            check = L.PaperReader(Path(tmp)).checker(pbench(name="Spider"), "1809.08887")
            self.assertEqual(check("code", "fork/spider", False), "taoyds/spider")   # a fork gives its parent
            self.assertIsNone(check("code", "fork/other", False))
            self.assertIsNone(check("code", "gone/repo", False))
            # Strict: the name must be in the description, homepage or the README's opening.
            self.assertIsNone(check("code", "lm-sys/tool", True))
            self.assertEqual(check("code", "lm-sys/tool", False), "lm-sys/Tool")
            self.assertEqual(check("code", "acme/wb", True), "acme/wb")

    def test_combine_keeps_the_paper_clock(self):
        prev = {"id": "bp-1", "checked": "2026-01-01", "tried": [L.RADAR, L.HF_PAPER, L.PAPER_LINKS],
                "paper_checked": "2026-12-01", "paper_arxiv": "2601.00001", "links": []}
        new = {"id": "bp-1", "checked": "2026-12-05", "tried": [L.RADAR], "links": []}
        row = L.combine(prev, new, "2026-11-21")
        self.assertEqual(row["paper_checked"], "2026-12-01")
        self.assertIn(L.HF_PAPER, row["tried"])


if __name__ == "__main__":
    unittest.main()
