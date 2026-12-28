"""
Offline tests of the account-wide daily budget cap (policy ads.max_account_daily_budget_eur) and of the read-back
after a budget or status change. A small fake account stands in for Google Ads.
"""
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG))
sys.path.insert(0, str(PKG / "tests"))
import policy_env  # noqa: F401  (pins the fictional test policy before anything reads it)

from test_campaign_creation import AuditLogCase

from core import policy
from shield.models_campaign import CampaignBudgetUpdateRequest, CampaignStatusUpdateRequest, CreateSearchCampaignRequest
from tools import campaign_tools


class FakeAccount:
    """campaigns: id -> [status, budget resource]; budgets: resource -> micros. Mutations change it unless ignore_writes."""

    def __init__(self, campaigns, budgets, ignore_writes=False):
        self.campaigns = {k: list(v) for k, v in campaigns.items()}
        self.budgets = {k: int(v * 1_000_000) for k, v in budgets.items()}
        self.ignore_writes = ignore_writes
        self.writes = 0
        self.client = mock.MagicMock()
        self.client.enums.CampaignStatusEnum = SimpleNamespace(ENABLED="ENABLED", PAUSED="PAUSED")
        self.client.get_type.side_effect = lambda name: mock.MagicMock()
        self.client.get_service.side_effect = lambda name: self
        self.fail_reads = False

    def campaign_path(self, customer_id, campaign_id):
        return f"customers/{customer_id}/campaigns/{campaign_id}"

    def search(self, customer_id, query):
        if self.fail_reads:
            raise RuntimeError("Google Ads is not reachable")
        rows = [SimpleNamespace(
            campaign=SimpleNamespace(id=cid, name=f"C{cid}", status=SimpleNamespace(name=status), campaign_budget=res),
            campaign_budget=SimpleNamespace(resource_name=res, amount_micros=self.budgets[res]))
            for cid, (status, res) in self.campaigns.items()]
        wanted = re.search(r"campaign\.id = (\d+)", query)
        if wanted:
            rows = [r for r in rows if r.campaign.id == wanted.group(1)]
        if "campaign.status = 'ENABLED'" in query:
            rows = [r for r in rows if r.campaign.status.name == "ENABLED"]
        return rows

    def mutate_campaign_budgets(self, customer_id, operations):
        self.writes += 1
        if not self.ignore_writes:
            update = operations[0].update
            self.budgets[update.resource_name] = update.amount_micros

    def mutate_campaigns(self, customer_id, operations):
        self.writes += 1
        if not self.ignore_writes:
            update = operations[0].update
            self.campaigns[update.resource_name.split("/")[-1]][0] = update.status


class BudgetCapCase(AuditLogCase):
    def run_on(self, account, func, req, cap=100):
        with mock.patch.object(campaign_tools, "get_ads_client", return_value=account.client), \
                mock.patch.object(campaign_tools.protobuf_helpers, "field_mask", return_value=None), \
                policy.override({"ads": {"max_account_daily_budget_eur": cap, "default_geo": [2276], "default_language": [1001]}}):
            return func(req)

    def set_budget(self, account, campaign_id, eur, **kw):
        return self.run_on(account, campaign_tools.update_campaign_budget,
                           CampaignBudgetUpdateRequest(campaign_id=campaign_id, budget_eur=eur), **kw)

    def set_status(self, account, campaign_id, enabled, **kw):
        return self.run_on(account, campaign_tools.update_campaign_status,
                           CampaignStatusUpdateRequest(campaign_id=campaign_id, enabled=enabled), **kw)

    def assert_refused(self, res, account, code="ACCOUNT_BUDGET_CAP"):
        self.assertFalse(res.success)
        self.assertEqual(res.error.code, code)
        self.assertEqual(account.writes, 0)


class SetBudgetTests(BudgetCapCase):
    def account(self, **kw):
        return FakeAccount({"1": ("ENABLED", "b1"), "2": ("ENABLED", "b2"), "3": ("PAUSED", "b3")},
                           {"b1": 40, "b2": 30, "b3": 50}, **kw)

    def test_total_exactly_at_the_cap_is_allowed(self):
        acc = self.account()
        res = self.set_budget(acc, "1", 70)
        self.assertTrue(res.success, res.error)
        self.assertEqual(acc.budgets["b1"], 70_000_000)
        self.assertIn("was 40.00", res.data)

    def test_one_cent_over_the_cap_is_refused_before_the_write(self):
        acc = self.account()
        res = self.set_budget(acc, "1", 70.01)
        self.assert_refused(res, acc)
        self.assertIn("ads.max_account_daily_budget_eur", res.error.message)

    def test_a_budget_over_the_cap_can_still_be_lowered(self):
        acc = FakeAccount({"1": ("ENABLED", "b1"), "2": ("ENABLED", "b2")}, {"b1": 90, "b2": 90})
        self.assertTrue(self.set_budget(acc, "1", 80).success)

    def test_a_paused_campaign_spends_nothing_and_is_not_blocked(self):
        self.assertTrue(self.set_budget(self.account(), "3", 100).success)

    def test_zero_switches_the_cap_off(self):
        self.assertTrue(self.set_budget(self.account(), "1", 100, cap=0).success)

    def test_a_shared_budget_counts_once(self):
        acc = FakeAccount({"1": ("ENABLED", "b1"), "2": ("ENABLED", "b1")}, {"b1": 60})
        self.assertTrue(self.set_budget(acc, "1", 90).success)

    def test_a_paused_campaign_on_an_active_shared_budget_is_checked(self):
        acc = FakeAccount({"1": ("ENABLED", "b1"), "2": ("PAUSED", "b1"), "3": ("ENABLED", "b3")}, {"b1": 40, "b3": 40})
        self.assert_refused(self.set_budget(acc, "2", 70), acc)

    def test_a_write_google_did_not_keep_is_reported(self):
        res = self.set_budget(self.account(ignore_writes=True), "1", 50)
        self.assertFalse(res.success)
        self.assertEqual(res.error.code, "NOT_APPLIED")

    def test_no_write_when_the_total_cannot_be_read(self):
        acc = self.account()
        acc.fail_reads = True
        self.assertFalse(self.set_budget(acc, "1", 50).success)
        self.assertEqual(acc.writes, 0)


class EnableCampaignTests(BudgetCapCase):
    def account(self, **kw):
        return FakeAccount({"1": ("ENABLED", "b1"), "2": ("PAUSED", "b2")}, {"b1": 60, "b2": 50}, **kw)

    def test_enabling_over_the_cap_is_refused(self):
        acc = self.account()
        self.assert_refused(self.set_status(acc, "2", True), acc)
        self.assertEqual(acc.campaigns["2"][0], "PAUSED")

    def test_enabling_under_the_cap_works(self):
        acc = self.account()
        self.assertTrue(self.set_status(acc, "2", True, cap=110).success)
        self.assertEqual(acc.campaigns["2"][0], "ENABLED")

    def test_pausing_is_never_blocked(self):
        acc = FakeAccount({"1": ("ENABLED", "b1")}, {"b1": 500})
        self.assertTrue(self.set_status(acc, "1", False).success)

    def test_a_status_google_did_not_keep_is_reported(self):
        res = self.set_status(self.account(ignore_writes=True), "1", False)
        self.assertEqual(res.error.code, "NOT_APPLIED")

    def test_unknown_campaign(self):
        acc = self.account()
        self.assertFalse(self.set_status(acc, "77", True).success)
        self.assertEqual(acc.writes, 0)


class CreateEnabledCampaignTests(BudgetCapCase):
    def create(self, account, status):
        return self.run_on(account, campaign_tools.create_search_campaign, CreateSearchCampaignRequest(
            name="Test", ad_group_name="AG", budget_eur=20, status=status))

    def test_enabled_over_the_cap_creates_nothing(self):
        acc = FakeAccount({"1": ("ENABLED", "b1")}, {"b1": 90})
        self.assert_refused(self.create(acc, "ENABLED"), acc)

    def test_a_paused_campaign_does_not_ask_for_the_total(self):
        acc = FakeAccount({"1": ("ENABLED", "b1")}, {"b1": 90})
        res = self.create(acc, "PAUSED")
        self.assertNotEqual(getattr(res.error, "code", None), "ACCOUNT_BUDGET_CAP")


class PolicyKeyTests(unittest.TestCase):
    def test_default_is_100(self):
        with policy.override({}):
            self.assertEqual(policy.max_account_daily_budget_eur(), 100)

    def test_whole_and_decimal_numbers(self):
        for value in (250, 99.5, 0):
            with policy.override({"ads": {"max_account_daily_budget_eur": value}}):
                self.assertEqual(policy.max_account_daily_budget_eur(), value)

    def test_wrong_values_stop_the_server(self):
        for value in (-1, True, "100", float("nan"), float("inf"), None):
            with self.assertRaises(policy.PolicyError), policy.override({"ads": {"max_account_daily_budget_eur": value}}):
                pass


if __name__ == "__main__":
    unittest.main()
