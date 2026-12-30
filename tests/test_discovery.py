"""Small offline responses for the seven public discovery paths."""

import datetime as dt
import unittest
from unittest.mock import patch

from bp import common, export, resolve
from bp.collect import discovery as D, sources as S
from bp.judge import verify

DAY = dt.date(2026, 12, 12)


def collect(key):
    return D.collect(key, DAY, DAY, S.record)


class Discovery(unittest.TestCase):
    def test_catalogue_paths_never_claim_framework_repository(self):
        for key, (_, _, prefix, suffix) in D.CATALOGS.items():
            filename = "README.md" if suffix == "README.md" else "task" + suffix
            tree = [{"type": "blob", "path": prefix + "my_test/" + filename}]
            with patch.object(D, "tree", return_value=tree):
                records, _ = collect(key)
            self.assertEqual(len(records), 1)
            r = records[0]
            self.assertTrue(resolve.passes_rules(r)[0])
            self.assertIn("/my_test/", r["url"])
            self.assertEqual(resolve.link_kind(r["url"]), "web")

    def test_empty_tree_does_not_replace_catalogue(self):
        with patch.object(common, "fetch_json", return_value={"tree": [], "truncated": True}):
            with self.assertRaises(ValueError):
                collect("inspect")

    def test_openml_active_tasks(self):
        data = {
            "study_list": {
                "study": [
                    dict(
                        id="1",
                        name="A",
                        alias="A",
                        status="active",
                        main_entity_type="task",
                        creation_date="2020-04-04",
                    )
                ]
            }
        }
        with patch.object(common, "fetch_json", return_value=data):
            r = collect("openml")[0][0]
        self.assertIn("id=1", r["url"])
        self.assertTrue(resolve.passes_rules(r)[0])

    def test_acl_keeps_anthology_id_and_inline_text(self):
        xml = b'<collection><volume id="main"><paper id="9"><title>My <fixed-case>LLM</fixed-case> benchmark</title></paper></volume></collection>'
        r = list(D.anthology(xml, "2026.x", S.record))[0]
        self.assertIn("LLM", r["title"])
        self.assertEqual(r["url"], "https://aclanthology.org/2026.x-main.9/")

    def test_doi_filters_and_normalization(self):
        title = "A benchmark of language models"
        a = {"data": [{"id": "10.123/X", "attributes": {"titles": [{"title": title}]}}]}
        b = {
            "message": {
                "items": [
                    {"DOI": "10.123/x", "title": [title]},
                    {"DOI": "10.123/y", "title": ["Database microbenchmark"]},
                ]
            }
        }
        with patch.object(common, "fetch_json", side_effect=[a, b]):
            x, y = collect("datacite")[0], collect("crossref")[0]
        self.assertEqual(len(y), 1)
        self.assertEqual(x[0]["url"], y[0]["url"])

    def test_hf_pagination(self):
        def fake(url, response_headers, **kwargs):
            if "search=bench" in url:
                response_headers["link"] = '<https://huggingface.co/api/datasets?cursor=abc>; rel="next"'
                return [{"id": "a/bench", "createdAt": DAY.isoformat(), "likes": 4}]
            if "cursor=abc" in url:
                return [{"id": "b/bench", "createdAt": DAY.isoformat(), "likes": 4}]
            return []

        with patch.object(common, "fetch_json", side_effect=fake):
            rows, stats = S.hf_datasets(DAY)
        self.assertFalse(stats["truncated"])
        self.assertEqual(len(rows), 2)

    def test_status_distinguishes_truncation(self):
        stats = {"crossref": {"truncated": True}, "acl": {"failed": 1}}
        summary = export.run_summary(
            {"stages": [{"stage": "collect-sources", "result": {"connectors": stats}}]}
        )
        self.assertEqual(summary["connectors"]["crossref"]["state"], "partial")
        self.assertEqual(summary["connectors"]["acl"]["state"], "failed")

    def test_research_uses_only_the_supplied_evidence(self):
        target = {"scope": {"id": "one"}}
        sources = {"s1": {"url": "doc", "passages": {"s1.1": "Several users collaborate."}}}
        answer = dict(stars=4, evidence={"design": ["s1.1"]}, note="Concurrent editing.",
                      saturation="Earlier releases measured individual work.")
        with self.assertRaisesRegex(ValueError, "unknown passage"):
            verify.validate(dict(answer, evidence={"design": ["invented"]}), target, sources)
        review = verify.validate(answer, target, sources)
        self.assertEqual(verify.level(review), "critical")
        self.assertEqual(review["evidence"]["design"]["quote"], "Several users collaborate.")
