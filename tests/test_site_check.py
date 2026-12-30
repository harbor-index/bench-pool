import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from bp import common, export, site_check


class SiteCheck(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.state = self.directory / "state"
        self.row = dict(
            id="demo", level="critical", can_suggest=True, harbor="none", done=False, adapter=None
        )
        self.prio = dict(self.row, adapter_eligible=True)
        self.save()

    def save(self, evidence=None):
        root = self.directory
        common.write_jsonl(self.state / "priority.jsonl", [self.prio])
        files = {name: [] for name in export.FILES}
        if evidence is not None:
            files[self.row["detail_file"]] = evidence
        files["index.json"] = [{"id": "demo", "state": "candidate"}]
        files["candidates.json"] = [self.row]
        files["details.json"] = {}
        files["adapter.json"] = {"suggested": [self.row], "edition_suggestions": []}
        sizes = {}
        integrity = {}
        for name, obj in files.items():
            raw = json.dumps(obj).encode()
            (root / name).write_bytes(raw)
            sizes[name] = len(raw)
            integrity[name] = "sha256-" + base64.b64encode(hashlib.sha256(raw).digest()).decode()
        meta = dict(
            today="2026-12-12",
            funnel={"included": 1, "waiting": 0, "unreadable": 0, "excluded": 0, "levels": {"critical": 1}},
            report_review=dict(readings=0, pending=0),
            files=sizes,
            integrity=integrity,
            snapshot_id=hashlib.sha256(json.dumps(integrity, sort_keys=True).encode()).hexdigest()[:16],
        )
        common.write_json(root / "meta.json", meta)

    def test_bad_snapshot(self):
        self.assertEqual(site_check.validate(self.directory, self.state)["candidates"], 1)
        (self.directory / "details.json").write_text("[1]")
        with self.assertRaisesRegex(ValueError, "Snapshot mismatch"):
            site_check.validate(self.directory, self.state)

    def test_referenced_results_match_the_saved_priority(self):
        self.row["detail_file"] = export.EVIDENCE_FILES[0]
        self.prio.update(best=None, score_evidence=[])
        self.save({"demo": {"best": None, "score_evidence": []}})
        self.assertEqual(site_check.validate(self.directory, self.state)["candidates"], 1)
        for details in ({}, {"demo": {"best": None, "score_evidence": [{"score": 42}]}}):
            self.save(details)
            with self.assertRaisesRegex(ValueError, "Candidate evidence mismatch"):
                site_check.validate(self.directory, self.state)

    def test_semantic_checks(self):
        for bad, reason in [
            ({"done": True}, "Ineligible"),
            ({"score_pct": 87}, "Priority mismatch"),
            ({"report_readings": [{"url": "stale"}]}, "Stale report"),
        ]:
            with self.subTest(bad=bad):
                original = self.row
                self.row = dict(original, **bad)
                self.save()
                with self.assertRaisesRegex(ValueError, reason):
                    site_check.validate(self.directory, self.state)
                self.row = original
