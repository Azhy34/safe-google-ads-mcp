"""Offline tests of a new installation: credentials without a manager account or developer token, and the first log check."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG))
sys.path.insert(0, str(PKG / "tests"))
import policy_env  # noqa: F401  (pins the fictional test policy before anything reads it)

from pydantic import ValidationError
from google.ads.googleads.client import GoogleAdsClient

from core import client as core_client
from shield import cloud_sink, error_shield, preflight
from shield.models_adgroup import AdGroupBidUpdateRequest
from shield.models_campaign import CampaignBudgetUpdateRequest, CampaignCeilingStepRequest, CampaignStatusUpdateRequest
from shield.models_criterion import ApplyNegativeShieldRequest
from tools import history_tools, preflight_tools


class CredentialsTests(unittest.TestCase):
    ENV = {"GOOGLE_ADS_CLIENT_ID": "c", "GOOGLE_ADS_CLIENT_SECRET": "s", "GOOGLE_ADS_REFRESH_TOKEN": "r"}

    def load(self, login, token):
        """The real library checks the dictionary; only the OAuth object is a stand-in."""
        with mock.patch.dict(os.environ, {**self.ENV, "GOOGLE_ADS_DEVELOPER_TOKEN": token}), \
                mock.patch("google.ads.googleads.oauth2.get_credentials", return_value=object()):
            return GoogleAdsClient.load_from_dict(core_client._credentials(login))

    def test_no_manager_account_and_no_developer_token(self):
        client = self.load("", "")
        self.assertIsNone(client.login_customer_id)
        self.assertTrue(client.use_cloud_org_for_api_access)

    def test_manager_account_and_old_token_are_still_sent(self):
        client = self.load("1112223334", "old-token")
        self.assertEqual(client.login_customer_id, "1112223334")
        self.assertEqual(client.developer_token, "old-token")
        self.assertFalse(client.use_cloud_org_for_api_access)


class FirstLogCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.logs = Path(tmp.name)
        for patcher in (
            mock.patch.object(error_shield, "AUDIT_FILE", self.logs / "audit.jsonl"),
            mock.patch.object(history_tools, "AUDIT_FILE", self.logs / "audit.jsonl"),
            mock.patch.object(preflight, "STATE_FILE", self.logs / "preflight_state.json"),
            mock.patch.dict(preflight._state, {"open": False, "pending_verdict": None, "pending_checked_at": None, "pending_findings": []}),
            mock.patch.dict(cloud_sink._state, {"started": True, "logger": None, "tracer": None}),
            mock.patch.dict(os.environ, {"MCP_PREFLIGHT_REQUIRED": "1", "MCP_CLOUD_LOG_READER_CREDENTIALS": ""}),
            mock.patch.object(history_tools, "get_ads_client", return_value=self.empty_account()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def empty_account():
        client = mock.MagicMock()

        def search(customer_id=None, query="", **kwargs):
            if "customer.time_zone" in query:
                row = mock.MagicMock()
                row.customer.time_zone = "Europe/Berlin"
                return [row]
            return []
        client.get_service.return_value.search.side_effect = search
        return client

    def check(self):
        return preflight_tools.preflight_log_check.__wrapped__()

    def test_a_new_installation_can_start(self):
        report = self.check()
        self.assertEqual(report.verdict, "OK", [(c.name, c.status, c.summary) for c in report.checks])
        self.assertTrue(report.gate_open)
        self.assertIn("first run", " ".join(c.summary for c in report.checks))

    def test_a_journal_that_disappeared_still_stops_the_session(self):
        (self.logs / "preflight_state.json").write_text(json.dumps({"checked_at": "2026-12-20T10:00:00+00:00"}), encoding="utf-8")
        report = self.check()
        self.assertEqual(report.verdict, "ATTENTION")
        self.assertFalse(preflight.is_open())


class WriteIdTests(unittest.TestCase):
    def test_text_in_place_of_an_id_is_refused_before_a_write(self):
        cases = [(CampaignStatusUpdateRequest, {"enabled": True}, "campaign_id"), (CampaignBudgetUpdateRequest, {"budget_eur": 5}, "campaign_id"),
                 (CampaignCeilingStepRequest, {}, "campaign_id"), (AdGroupBidUpdateRequest, {"new_bid_eur": 0.5}, "ad_group_id"),
                 (ApplyNegativeShieldRequest, {}, "campaign_id")]
        for model, args, field in cases:
            for bad in ("Brand Search", "1 OR 1=1", "", "12\n"):
                with self.subTest(model=model.__name__, bad=bad), self.assertRaises(ValidationError) as caught:
                    model(**args, **{field: bad})
                self.assertIn(field, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
