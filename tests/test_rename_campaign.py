"""
Offline tests for rename_campaign / update_campaign_name: Pydantic validation,
dry_run preview, duplicate-name guard, no-op same name, explicit update_mask ('name'),
read-back verification, NOT_APPLIED / CAMPAIGN_NOT_FOUND handling, and audit logging.
All Google Ads services are mocked; audit output goes to a temporary file.

Run:
  <venv>/python.exe -m unittest discover -s google-ads/tests -p "test_rename_campaign.py" -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG))
sys.path.insert(0, str(PKG / "tests"))
import policy_env  # noqa: F401  (pins the fictional test policy before anything reads it)

from shield import cloud_sink, error_shield
from shield.error_shield import MUTATION_FUNCTIONS, build_request
from shield.models_campaign import CampaignNameUpdateRequest
from tools.campaign_tools import update_campaign_name
from tools.eval_tools import LEVER_GROUPS

CAMPAIGN = "2000000001"
OTHER_CAMPAIGN = "2000000002"


class AuditLogCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = Path(self.tmp.name) / "audit.jsonl"
        for patcher in (
            mock.patch.object(error_shield, "AUDIT_FILE", self.audit),
            mock.patch.dict(cloud_sink._state, {"started": True, "logger": None, "tracer": None}),
            mock.patch.dict(os.environ, {"MCP_PREFLIGHT_REQUIRED": "0"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def log_entries(self):
        if not self.audit.exists():
            return []
        return [json.loads(line) for line in self.audit.read_text(encoding="utf-8").splitlines() if line.strip()]


class _FakeMask:
    def __init__(self):
        self.paths = []


class _FakeCampaignOp:
    def __init__(self):
        self.update = SimpleNamespace(resource_name="", name="")
        self.update_mask = _FakeMask()


class _FakeClient:
    def __init__(self, initial_rows, readback_rows=None):
        self.initial_rows = initial_rows
        self.readback_rows = readback_rows
        self.search_calls = 0
        self.mutated_ops = []

    def get_service(self, name):
        if name == "GoogleAdsService":
            return self
        if name == "CampaignService":
            return self
        raise AssertionError(f"Unexpected service: {name}")

    def get_type(self, name):
        if name == "CampaignOperation":
            return _FakeCampaignOp()
        raise AssertionError(f"Unexpected type: {name}")

    def campaign_path(self, customer_id, campaign_id):
        return f"customers/{customer_id}/campaigns/{campaign_id}"

    def search(self, customer_id, query):
        self.search_calls += 1
        if self.search_calls == 1:
            return list(self.initial_rows)
        if self.readback_rows is not None:
            return list(self.readback_rows)
        return []

    def mutate_campaigns(self, customer_id, operations):
        self.mutated_ops.extend(operations)
        return SimpleNamespace(results=[])


def _row(cid, name, status="ENABLED"):
    return SimpleNamespace(campaign=SimpleNamespace(id=cid, name=name, status=status))


class CampaignNameContractTests(unittest.TestCase):
    def test_valid_request_and_registries(self):
        req = CampaignNameUpdateRequest(campaign_id=CAMPAIGN, new_name="  Brand [Shop] Search DE  ")
        self.assertEqual(req.new_name, "Brand [Shop] Search DE")
        self.assertFalse(req.dry_run)
        self.assertIn("update_campaign_name", MUTATION_FUNCTIONS)
        self.assertIn("update_campaign_name", LEVER_GROUPS["status"])

    def test_rejects_bad_inputs(self):
        for bad in (
            {"campaign_id": "abc", "new_name": "Valid"},
            {"campaign_id": CAMPAIGN, "new_name": ""},
            {"campaign_id": CAMPAIGN, "new_name": "   "},
            {"campaign_id": CAMPAIGN, "new_name": "Line1\nLine2"},
            {"campaign_id": CAMPAIGN, "new_name": "Tab\tName"},
            {"campaign_id": CAMPAIGN, "new_name": "X" * 129},
        ):
            with self.assertRaises(ValidationError):
                CampaignNameUpdateRequest(**bad)

    def test_build_request_rejects_empty_name(self):
        req, rejected = build_request("update_campaign_name", CampaignNameUpdateRequest, campaign_id=CAMPAIGN, new_name="  ")
        self.assertIsNone(req)
        self.assertIn("REQUEST_REJECTED", rejected)


class CampaignNameExecutionTests(AuditLogCase):
    def test_dry_run_previews_without_mutating(self):
        fake = _FakeClient([_row(CAMPAIGN, "Old Name")])
        req = CampaignNameUpdateRequest(campaign_id=CAMPAIGN, new_name="New Name", dry_run=True)
        with mock.patch("tools.campaign_tools.get_ads_client", return_value=fake):
            res = update_campaign_name(req)
        self.assertTrue(res.success)
        self.assertIn("DRY RUN", res.data)
        self.assertIn("'Old Name' -> 'New Name'", res.data)
        self.assertEqual(len(fake.mutated_ops), 0)

    def test_happy_path_mutates_with_name_mask_and_reads_back(self):
        fake = _FakeClient(
            initial_rows=[_row(CAMPAIGN, "Old Name"), _row(OTHER_CAMPAIGN, "Other")],
            readback_rows=[_row(CAMPAIGN, "Brand [Store] Search DE")],
        )
        req = CampaignNameUpdateRequest(campaign_id=CAMPAIGN, new_name="Brand [Store] Search DE")
        with mock.patch("tools.campaign_tools.get_ads_client", return_value=fake):
            res = update_campaign_name(req)
        self.assertTrue(res.success)
        self.assertIn("renamed: 'Old Name' -> 'Brand [Store] Search DE'", res.data)
        self.assertEqual(len(fake.mutated_ops), 1)
        self.assertEqual(fake.mutated_ops[0].update_mask.paths, ["name"])
        self.assertEqual(fake.mutated_ops[0].update.name, "Brand [Store] Search DE")
        entries = self.log_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["action_type"], "MUTATION")

    def test_duplicate_name_rejected_before_mutate(self):
        fake = _FakeClient([_row(CAMPAIGN, "Old Name"), _row(OTHER_CAMPAIGN, "Taken Name")])
        req = CampaignNameUpdateRequest(campaign_id=CAMPAIGN, new_name="Taken Name")
        with mock.patch("tools.campaign_tools.get_ads_client", return_value=fake):
            res = update_campaign_name(req)
        self.assertFalse(res.success)
        self.assertEqual(res.error.code, "DUPLICATE_CAMPAIGN_NAME")
        self.assertEqual(len(fake.mutated_ops), 0)

    def test_same_name_is_noop(self):
        fake = _FakeClient([_row(CAMPAIGN, "Same Name")])
        req = CampaignNameUpdateRequest(campaign_id=CAMPAIGN, new_name="Same Name")
        with mock.patch("tools.campaign_tools.get_ads_client", return_value=fake):
            res = update_campaign_name(req)
        self.assertTrue(res.success)
        self.assertIn("No change needed", res.data)
        self.assertEqual(len(fake.mutated_ops), 0)

    def test_campaign_not_found(self):
        fake = _FakeClient([_row(OTHER_CAMPAIGN, "Other")])
        req = CampaignNameUpdateRequest(campaign_id=CAMPAIGN, new_name="New Name")
        with mock.patch("tools.campaign_tools.get_ads_client", return_value=fake):
            res = update_campaign_name(req)
        self.assertFalse(res.success)
        self.assertEqual(res.error.code, "CAMPAIGN_NOT_FOUND")

    def test_readback_mismatch_returns_not_applied(self):
        fake = _FakeClient(
            initial_rows=[_row(CAMPAIGN, "Old Name")],
            readback_rows=[_row(CAMPAIGN, "Old Name")],
        )
        req = CampaignNameUpdateRequest(campaign_id=CAMPAIGN, new_name="New Name")
        with mock.patch("tools.campaign_tools.get_ads_client", return_value=fake):
            res = update_campaign_name(req)
        self.assertFalse(res.success)
        self.assertEqual(res.error.code, "NOT_APPLIED")


if __name__ == "__main__":
    unittest.main()
