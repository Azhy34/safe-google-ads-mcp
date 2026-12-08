"""
Offline tests for get_ad_group_audit_brief: Pydantic validation, Q2a+Q2b zero-impression
keyword merge, ad-group IS vs campaign budget-lost IS, first_page_cpc ceiling check,
device split, cross-group cannibalization, customer_asset extension fallback, RSA coverage,
and deterministic diagnostic flags.

Run:
  <venv>/python.exe -m unittest discover -s google-ads/tests -p "test_audit_brief.py" -v
"""
import os
import re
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
import policy_env  # noqa: F401

from shield import cloud_sink, error_shield
from shield.error_shield import build_request
from shield.models_audit_brief import AdGroupAuditBriefRequest
from tools.audit_brief_tools import get_ad_group_audit_brief

CAMPAIGN = "2000000001"
AD_GROUP = "3000000001"
OTHER_AG = "3000000002"


def _enum(name):
    return SimpleNamespace(name=name)


class _FakeAdsClient:
    def __init__(self, responses):
        self.responses = responses
        self.queries = []

    def get_service(self, name):
        if name == "GoogleAdsService":
            return self
        raise AssertionError(f"Unexpected service: {name}")

    def search(self, customer_id, query):
        self.queries.append(query)
        q_norm = " ".join(query.split())
        for marker, rows in self.responses:
            if marker in q_norm:
                return list(rows)
        return []


def _base_fixtures():
    q1a_rows = [
        SimpleNamespace(
            campaign=SimpleNamespace(
                id=CAMPAIGN,
                name="Brand Search DE - Site",
                status=_enum("ENABLED"),
                end_date_time="2020-01-01 23:59:59",
                network_settings=SimpleNamespace(target_search_network=False, target_content_network=False),
                target_spend=SimpleNamespace(cpc_bid_ceiling_micros=600_000),
            ),
            campaign_budget=SimpleNamespace(amount_micros=8_000_000),
        )
    ]
    q1b_rows = [
        SimpleNamespace(
            campaign=SimpleNamespace(id=CAMPAIGN),
            metrics=SimpleNamespace(search_budget_lost_impression_share=0.12),
        )
    ]
    q3a_meta = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP, name="Boys Room", status=_enum("ENABLED"))
        )
    ]
    q3a_metrics = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            metrics=SimpleNamespace(
                cost_micros=28_500_000,
                clicks=50,
                impressions=1000,
                conversions=0.0,
                all_conversions=0.0,
                search_impression_share=0.35,
                search_rank_lost_impression_share=0.55,
                top_impression_percentage=0.62,
                absolute_top_impression_percentage=0.25,
            ),
        )
    ]
    q3b_device = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            segments=SimpleNamespace(device=_enum("MOBILE")),
            metrics=SimpleNamespace(cost_micros=24_000_000, clicks=42, impressions=800, conversions=0.0),
        ),
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            segments=SimpleNamespace(device=_enum("DESKTOP")),
            metrics=SimpleNamespace(cost_micros=4_500_000, clicks=8, impressions=200, conversions=0.0),
        ),
    ]
    # 3 keywords: kw1 has spend & BELOW_AVERAGE LP + first_page > ceiling; kw2 has 0 impressions & RARELY_SERVED; kw3 has QS 3
    q2a_kws = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            ad_group_criterion=SimpleNamespace(
                criterion_id=101,
                keyword=SimpleNamespace(text="boys room wallpaper", match_type=_enum("EXACT")),
                status=_enum("ENABLED"),
                system_serving_status=_enum("ELIGIBLE"),
                quality_info=SimpleNamespace(
                    quality_score=7,
                    search_predicted_ctr=_enum("ABOVE_AVERAGE"),
                    creative_quality_score=_enum("ABOVE_AVERAGE"),
                    post_click_quality_score=_enum("BELOW_AVERAGE"),
                ),
                position_estimates=SimpleNamespace(first_page_cpc_micros=750_000, top_of_page_cpc_micros=950_000),
            ),
        ),
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            ad_group_criterion=SimpleNamespace(
                criterion_id=102,
                keyword=SimpleNamespace(text="rare niche mural", match_type=_enum("EXACT")),
                status=_enum("ENABLED"),
                system_serving_status=_enum("RARELY_SERVED"),
                quality_info=SimpleNamespace(
                    quality_score=None,
                    search_predicted_ctr=None,
                    creative_quality_score=None,
                    post_click_quality_score=None,
                ),
                position_estimates=SimpleNamespace(first_page_cpc_micros=0, top_of_page_cpc_micros=0),
            ),
        ),
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            ad_group_criterion=SimpleNamespace(
                criterion_id=103,
                keyword=SimpleNamespace(text="boys room wallpaper", match_type=_enum("PHRASE")),
                status=_enum("ENABLED"),
                system_serving_status=_enum("RARELY_SERVED"),
                quality_info=SimpleNamespace(
                    quality_score=3,
                    search_predicted_ctr=_enum("BELOW_AVERAGE"),
                    creative_quality_score=_enum("AVERAGE"),
                    post_click_quality_score=_enum("BELOW_AVERAGE"),
                ),
                position_estimates=SimpleNamespace(first_page_cpc_micros=400_000, top_of_page_cpc_micros=700_000),
            ),
        ),
    ]
    # Only kw 101 has impressions in keyword_view
    q2b_metrics = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            ad_group_criterion=SimpleNamespace(criterion_id=101),
            metrics=SimpleNamespace(cost_micros=28_500_000, clicks=50, impressions=1000, conversions=0.0),
        )
    ]
    q4a_ads = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            ad_group_ad=SimpleNamespace(
                status=_enum("ENABLED"),
                ad_strength=_enum("GOOD"),
                policy_summary=SimpleNamespace(approval_status=_enum("APPROVED")),
                ad=SimpleNamespace(
                    id=501,
                    final_urls=["https://example-shop.test/boys-room"],
                    responsive_search_ad=SimpleNamespace(
                        headlines=[
                            SimpleNamespace(text="{KeyWord:Kids Mural}", pinned_field=_enum("HEADLINE_1")),
                            SimpleNamespace(text="Custom Wall Murals", pinned_field=None),
                        ],
                        descriptions=[SimpleNamespace(text="Printed to order.")],
                    ),
                ),
            ),
        )
    ]
    q4b_asset_view = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            ad_group_ad_asset_view=SimpleNamespace(performance_label=_enum("LOW")),
        )
    ]
    q5_terms = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            search_term_view=SimpleNamespace(search_term="cool boys wallpaper", status=_enum("NONE")),
            metrics=SimpleNamespace(cost_micros=5_000_000, clicks=9, impressions=80, conversions=0.0),
        )
    ]
    q6_ag_assets = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=AD_GROUP),
            asset=SimpleNamespace(
                id=901,
                image_asset=SimpleNamespace(full_size=SimpleNamespace(width_pixels=600, height_pixels=600)),
            ),
            ad_group_asset=SimpleNamespace(field_type=_enum("AD_IMAGE")),
        )
    ]
    q6_camp_assets = [
        SimpleNamespace(campaign=SimpleNamespace(id=CAMPAIGN), campaign_asset=SimpleNamespace(field_type=_enum("AD_IMAGE"))),
        SimpleNamespace(campaign=SimpleNamespace(id=CAMPAIGN), campaign_asset=SimpleNamespace(field_type=_enum("SITELINK"))),
        SimpleNamespace(campaign=SimpleNamespace(id=CAMPAIGN), campaign_asset=SimpleNamespace(field_type=_enum("CALLOUT"))),
    ]
    # Structured snippet provided at customer_asset level -> no MISSING_EXTENSIONS!
    q6_cust_assets = [
        SimpleNamespace(customer_asset=SimpleNamespace(field_type=_enum("STRUCTURED_SNIPPET"))),
    ]
    q6_cross = [
        SimpleNamespace(
            ad_group=SimpleNamespace(id=OTHER_AG, name="General Hub"),
            ad_group_criterion=SimpleNamespace(
                keyword=SimpleNamespace(text="boys room wallpaper", match_type=_enum("EXACT"))
            ),
        )
    ]

    # Order matters: more specific markers first
    return [
        ("search_budget_lost_impression_share", q1b_rows),
        ("campaign_budget.amount_micros", q1a_rows),
        ("segments.device", q3b_device),
        ("search_rank_lost_impression_share", q3a_metrics),
        ("SELECT campaign.id, ad_group.id, ad_group.name, ad_group.status FROM ad_group", q3a_meta),
        ("ad_group_criterion.position_estimates", q2a_kws),
        ("FROM keyword_view", q2b_metrics),
        ("FROM ad_group_ad_asset_view", q4b_asset_view),
        ("FROM ad_group_ad", q4a_ads),
        ("FROM search_term_view", q5_terms),
        ("FROM ad_group_asset", q6_ag_assets),
        ("FROM campaign_asset", q6_camp_assets),
        ("FROM customer_asset", q6_cust_assets),
        ("ad_group.status = 'ENABLED'", q6_cross),
    ]


class AuditBriefTests(unittest.TestCase):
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

    def test_contract_validation(self):
        req = AdGroupAuditBriefRequest(campaign_id=CAMPAIGN, ad_group_id=AD_GROUP, days=14)
        self.assertEqual(req.days, 14)
        for bad in (
            {"campaign_id": "abc", "ad_group_id": AD_GROUP},
            {"campaign_id": CAMPAIGN, "ad_group_id": "xyz"},
            {"campaign_id": CAMPAIGN, "ad_group_id": AD_GROUP, "days": 0},
            {"campaign_id": CAMPAIGN, "ad_group_id": AD_GROUP, "days": 91},
        ):
            with self.assertRaises(ValidationError):
                AdGroupAuditBriefRequest(**bad)
        _, rejected = build_request("get_ad_group_audit_brief", AdGroupAuditBriefRequest, action_type="READ", campaign_id="bad", ad_group_id=AD_GROUP)
        self.assertIn("REQUEST_REJECTED", rejected)

    def test_full_brief_flags_merge_and_customer_asset_fallback(self):
        fake = _FakeAdsClient(_base_fixtures())
        req = AdGroupAuditBriefRequest(campaign_id=CAMPAIGN, ad_group_id=AD_GROUP, days=30)
        with mock.patch("tools.audit_brief_tools.get_ads_client", return_value=fake):
            res = get_ad_group_audit_brief(req)

        self.assertTrue(res.success, res.error)
        b = res.data
        # Zero-impression keywords preserved via Q2a + Q2b merge
        self.assertEqual(b.enabled_keywords_count, 3)
        self.assertEqual(b.zero_impression_keywords_count, 2)
        self.assertEqual(b.rarely_served_keywords_count, 2)
        self.assertEqual(b.below_avg_lp_ratio, 1.0)
        # Ad-group level IS & device split
        self.assertEqual(b.campaign_lost_to_budget_pct, 12.0)
        self.assertEqual(b.group_search_is_pct, 35.0)
        self.assertEqual(b.group_lost_to_rank_pct, 55.0)
        self.assertEqual(b.device_split[0].device, "MOBILE")
        self.assertAlmostEqual(b.device_split[0].cost_share_pct, 84.2, places=1)
        # Customer asset fallback satisfied snippets -> no MISSING_EXTENSIONS
        self.assertTrue(b.assets.has_snippets)
        self.assertNotIn("MISSING_EXTENSIONS", b.flags)
        # Expected diagnostic flags
        for expected in (
            "EXPIRED_END_DATE",
            "CEILING_BELOW_FIRST_PAGE",
            "CEILING_CAPPED_RANK_LOSS",
            "LP_BELOW_AVERAGE",
            "LOW_QS_KEYWORDS",
            "LOW_SEARCH_VOLUME_BLOAT",
            "PHRASE_EXACT_DUPLICATES",
            "CROSS_GROUP_CANNIBALIZATION",
            "UNHARVESTED_TOP_TERMS",
            "MOBILE_HEAVY_SPEND",
            "RSA_LOW_PERFORMING_ASSETS",
            "MISSING_TOP_KEYWORDS_IN_RSA",
            "CAMPAIGN_IMAGE_POLLUTION",
            "MISSING_IMAGE_RATIO",
            "LOW_RES_IMAGES",
            "ZERO_CONVERSIONS_HIGH_CLICKS",
        ):
            self.assertIn(expected, b.flags)
        # Every WHERE-referenced field (other than segments.date) must be in SELECT
        # to prevent Google Ads live API EXPECTED_REFERENCED_FIELD_IN_SELECT_CLAUSE.
        for q in fake.queries:
            select_part, rest = q.split("FROM", 1)
            where_part = rest.split("WHERE", 1)[1] if "WHERE" in rest else ""
            select_fields = set(re.findall(r"[a-z_]+(?:\.[a-z_]+)+", select_part))
            where_fields = set(re.findall(r"([a-z_]+(?:\.[a-z_]+)+)\s*(?:=|!=|IN|BETWEEN|>|<)", where_part))
            missing = (where_fields - {"segments.date"}) - select_fields
            self.assertEqual(missing, set(), f"WHERE fields missing from SELECT in query:\n{q}")

    def test_campaign_not_found(self):
        fake = _FakeAdsClient([])
        req = AdGroupAuditBriefRequest(campaign_id=CAMPAIGN, ad_group_id=AD_GROUP)
        with mock.patch("tools.audit_brief_tools.get_ads_client", return_value=fake):
            res = get_ad_group_audit_brief(req)
        self.assertFalse(res.success)
        self.assertEqual(res.error.code, "CAMPAIGN_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
