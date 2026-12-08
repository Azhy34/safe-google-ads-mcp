"""Deterministic, token-efficient Ad Group Audit Brief tool (READ-ONLY).

Aggregates campaign settings, ad-group Impression Share & device split, full keyword roster
(including zero-impression keywords via ad_group_criterion + keyword_view merge), RSA health,
top search terms, cross-group conflicts, and account/campaign/group asset coverage in Python
so an LLM agent receives a single compact JSON brief (~1.8 KB) with precomputed flags[].
"""
import contextvars
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import policy
from core.client import get_ads_client
from core.config import CUSTOMER_ID
from shield.error_shield import ApiError, ServiceResult, Telemetry, handle_google_ads_errors
from shield.models_audit_brief import (
    AdGroupAuditBrief,
    AdGroupAuditBriefRequest,
    AssetsBriefSummary,
    CampaignAuditScorecard,
    CampaignAuditScorecardRequest,
    CampaignScorecardRow,
    DeviceSplitRow,
    KeywordBriefRow,
    RsaBriefSummary,
    SearchTermBriefRow,
)

LOW_RES_THRESHOLD_PX = 800
TOP_KEYWORDS_LIMIT = 10
TOP_SEARCH_TERMS_LIMIT = 15
GAQL_MAX_WORKERS = 8


def _search_parallel(
    ga_service: Any, customer_id: str, queries: Dict[str, str], max_workers: int = GAQL_MAX_WORKERS
) -> Dict[str, list]:
    """Run independent GAQL queries concurrently while propagating W3C/OTel contextvars."""
    if not queries:
        return {}
    results: Dict[str, list] = {}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(queries))) as pool:
        futs = {
            key: pool.submit(
                contextvars.copy_context().run,
                lambda q=q: list(ga_service.search(customer_id=customer_id, query=q)),
            )
            for key, q in queries.items()
        }
        for key, fut in futs.items():
            results[key] = fut.result()
    return results


def _enum_name(val: Any) -> Optional[str]:
    if val is None:
        return None
    name = getattr(val, "name", None)
    if name:
        return None if name in ("UNSPECIFIED", "UNKNOWN") else name
    s = str(val)
    return None if s in ("", "UNSPECIFIED", "UNKNOWN", "0") else s


def _pct(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if f <= 0.0:
        return 0.0
    return round(f * 100.0, 1)


def _micros_to_eur(val: Any) -> Optional[float]:
    if not val:
        return None
    try:
        m = int(val)
    except (TypeError, ValueError):
        return None
    return round(m / 1_000_000.0, 2) if m > 0 else None


def _is_expired_end_date(end_date_time: Optional[str], today: date) -> bool:
    if not end_date_time:
        return False
    raw = str(end_date_time).strip()[:10]
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        return False
    return parsed < today


def _check_rsa_policy(final_url: Optional[str], headlines: List[str], descriptions: List[str]) -> List[str]:
    violations: List[str] = []
    if not final_url:
        return violations
    url_lower = final_url.lower()
    all_text_lower = " ".join(headlines + descriptions).lower()
    for rule in policy.url_rules():
        if rule.host_contains.lower() not in url_lower:
            continue
        if rule.require_query and rule.require_query.lower() not in url_lower:
            violations.append(f"URL missing required query '{rule.require_query}'")
        if rule.forbid_query and rule.forbid_query.lower() in url_lower:
            violations.append(f"URL contains forbidden query '{rule.forbid_query}'")
        for term in rule.forbid_text:
            if term.lower() in all_text_lower:
                violations.append(f"Copy contains forbidden term '{term}'")
    return violations


@handle_google_ads_errors
def get_ad_group_audit_brief(
    req: AdGroupAuditBriefRequest, customer_id: str = CUSTOMER_ID
) -> AdGroupAuditBrief:
    """Read-only macro audit of one Ad Group across 6 lightweight GAQL slices."""
    client = get_ads_client()
    ga_service = client.get_service("GoogleAdsService")

    today = date.today()
    start_date = (today - timedelta(days=req.days - 1)).isoformat()
    end_date = today.isoformat()
    date_range = f"{start_date}..{end_date}"

    # Stage 1: Campaign & Ad Group identity in parallel (fail-fast if either is missing)
    q1a = f"""
        SELECT
            campaign.id, campaign.name, campaign.status,
            campaign.end_date_time,
            campaign.network_settings.target_search_network,
            campaign.network_settings.target_content_network,
            campaign.target_spend.cpc_bid_ceiling_micros,
            campaign_budget.amount_micros
        FROM campaign
        WHERE campaign.id = {req.campaign_id} AND campaign.status != 'REMOVED'
        LIMIT 1
    """
    q3a_meta = f"""
        SELECT campaign.id, ad_group.id, ad_group.name, ad_group.status
        FROM ad_group
        WHERE campaign.id = {req.campaign_id} AND ad_group.id = {req.ad_group_id} AND ad_group.status != 'REMOVED'
        LIMIT 1
    """
    stage1 = _search_parallel(ga_service, customer_id, {"q1a": q1a, "q3a_meta": q3a_meta}, max_workers=2)
    camp_rows = stage1["q1a"]
    if not camp_rows:
        return ServiceResult(
            success=False,
            error=ApiError(
                code="CAMPAIGN_NOT_FOUND",
                message=f"Campaign {req.campaign_id} does not exist in this account.",
                trigger=req.campaign_id,
                field_path=["campaign_id"],
            ),
            telemetry=Telemetry(latency_ms=0.0),
        )
    ag_rows = stage1["q3a_meta"]
    if not ag_rows:
        return ServiceResult(
            success=False,
            error=ApiError(
                code="AD_GROUP_NOT_FOUND",
                message=f"Ad group {req.ad_group_id} not found in campaign {req.campaign_id}.",
                trigger=req.ad_group_id,
                field_path=["ad_group_id"],
            ),
            telemetry=Telemetry(latency_ms=0.0),
        )
    camp = camp_rows[0].campaign
    budget = camp_rows[0].campaign_budget
    camp_status = _enum_name(camp.status) or "UNKNOWN"
    daily_budget_eur = round((getattr(budget, "amount_micros", 0) or 0) / 1_000_000.0, 2)
    cpc_ceiling_eur = _micros_to_eur(getattr(getattr(camp, "target_spend", None), "cpc_bid_ceiling_micros", None))
    end_date_time = getattr(camp, "end_date_time", None) or None
    net = getattr(camp, "network_settings", None)
    dirty_networks = bool(
        getattr(net, "target_search_network", False) or getattr(net, "target_content_network", False)
    )
    ag = ag_rows[0].ad_group
    ag_name = ag.name
    ag_status = _enum_name(ag.status) or "UNKNOWN"

    # Stage 2: Execute all 12 independent GAQL slices in parallel under the same W3C trace_id
    q1b = f"""
        SELECT campaign.id, metrics.search_budget_lost_impression_share
        FROM campaign
        WHERE campaign.id = {req.campaign_id}
          AND segments.date BETWEEN '{start_date}' AND '{end_date}'
    """
    q3a_metrics = f"""
        SELECT
            campaign.id,
            ad_group.id,
            metrics.cost_micros, metrics.clicks, metrics.impressions,
            metrics.conversions, metrics.all_conversions,
            metrics.search_impression_share,
            metrics.search_rank_lost_impression_share,
            metrics.top_impression_percentage,
            metrics.absolute_top_impression_percentage
        FROM ad_group
        WHERE campaign.id = {req.campaign_id} AND ad_group.id = {req.ad_group_id}
          AND segments.date BETWEEN '{start_date}' AND '{end_date}'
    """
    q3b = f"""
        SELECT
            campaign.id, ad_group.id, segments.device,
            metrics.cost_micros, metrics.clicks, metrics.impressions, metrics.conversions
        FROM ad_group
        WHERE campaign.id = {req.campaign_id} AND ad_group.id = {req.ad_group_id}
          AND segments.date BETWEEN '{start_date}' AND '{end_date}'
    """
    q2a = f"""
        SELECT
            campaign.id,
            ad_group.id,
            ad_group_criterion.criterion_id,
            ad_group_criterion.type,
            ad_group_criterion.negative,
            ad_group_criterion.keyword.text,
            ad_group_criterion.keyword.match_type,
            ad_group_criterion.status,
            ad_group_criterion.system_serving_status,
            ad_group_criterion.quality_info.quality_score,
            ad_group_criterion.quality_info.search_predicted_ctr,
            ad_group_criterion.quality_info.creative_quality_score,
            ad_group_criterion.quality_info.post_click_quality_score,
            ad_group_criterion.position_estimates.first_page_cpc_micros,
            ad_group_criterion.position_estimates.top_of_page_cpc_micros
        FROM ad_group_criterion
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.id = {req.ad_group_id}
          AND ad_group_criterion.type = 'KEYWORD'
          AND ad_group_criterion.negative = FALSE
          AND ad_group_criterion.status != 'REMOVED'
    """
    q2b = f"""
        SELECT
            campaign.id,
            ad_group.id,
            ad_group_criterion.criterion_id,
            metrics.cost_micros, metrics.clicks, metrics.impressions, metrics.conversions
        FROM keyword_view
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.id = {req.ad_group_id}
          AND segments.date BETWEEN '{start_date}' AND '{end_date}'
    """
    q4a = f"""
        SELECT
            campaign.id,
            ad_group.id,
            ad_group_ad.ad.id,
            ad_group_ad.ad.type,
            ad_group_ad.status,
            ad_group_ad.ad_strength,
            ad_group_ad.policy_summary.approval_status,
            ad_group_ad.ad.final_urls,
            ad_group_ad.ad.responsive_search_ad.headlines,
            ad_group_ad.ad.responsive_search_ad.descriptions
        FROM ad_group_ad
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.id = {req.ad_group_id}
          AND ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'
          AND ad_group_ad.status != 'REMOVED'
    """
    q4b = f"""
        SELECT
            campaign.id,
            ad_group.id,
            ad_group_ad.status,
            ad_group_ad_asset_view.enabled,
            ad_group_ad_asset_view.performance_label
        FROM ad_group_ad_asset_view
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.id = {req.ad_group_id}
          AND ad_group_ad.status = 'ENABLED'
          AND ad_group_ad_asset_view.enabled = TRUE
    """
    q5 = f"""
        SELECT
            campaign.id,
            ad_group.id,
            search_term_view.search_term,
            search_term_view.status,
            metrics.cost_micros, metrics.clicks, metrics.impressions, metrics.conversions
        FROM search_term_view
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.id = {req.ad_group_id}
          AND segments.date BETWEEN '{start_date}' AND '{end_date}'
    """
    q6_ag_assets = f"""
        SELECT
            campaign.id,
            ad_group.id,
            asset.id,
            asset.name,
            ad_group_asset.field_type,
            ad_group_asset.status,
            asset.image_asset.full_size.width_pixels,
            asset.image_asset.full_size.height_pixels
        FROM ad_group_asset
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.id = {req.ad_group_id}
          AND ad_group_asset.status = 'ENABLED'
    """
    q6_camp_assets = f"""
        SELECT campaign.id, campaign_asset.field_type, campaign_asset.status
        FROM campaign_asset
        WHERE campaign.id = {req.campaign_id} AND campaign_asset.status = 'ENABLED'
    """
    q6_cust_assets = """
        SELECT customer_asset.field_type, customer_asset.status
        FROM customer_asset
        WHERE customer_asset.status = 'ENABLED'
    """
    q6_cross = f"""
        SELECT
            campaign.id,
            ad_group.id, ad_group.name, ad_group.status,
            ad_group_criterion.type,
            ad_group_criterion.negative,
            ad_group_criterion.status,
            ad_group_criterion.keyword.text,
            ad_group_criterion.keyword.match_type
        FROM ad_group_criterion
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.status = 'ENABLED'
          AND ad_group_criterion.type = 'KEYWORD'
          AND ad_group_criterion.negative = FALSE
          AND ad_group_criterion.status = 'ENABLED'
    """
    batch = _search_parallel(
        ga_service,
        customer_id,
        {
            "q1b": q1b,
            "q3a_metrics": q3a_metrics,
            "q3b": q3b,
            "q2a": q2a,
            "q2b": q2b,
            "q4a": q4a,
            "q4b": q4b,
            "q5": q5,
            "q6_ag_assets": q6_ag_assets,
            "q6_camp_assets": q6_camp_assets,
            "q6_cust_assets": q6_cust_assets,
            "q6_cross": q6_cross,
        },
    )

    camp_lost_budget: Optional[float] = None
    for row in batch["q1b"]:
        val = getattr(row.metrics, "search_budget_lost_impression_share", None)
        if val is not None:
            camp_lost_budget = _pct(val)

    group_cost_micros = 0
    group_clicks = 0
    group_impressions = 0
    group_conversions = 0.0
    group_all_conversions = 0.0
    group_search_is = None
    group_lost_rank = None
    group_top_is = None
    group_abs_top_is = None
    for row in batch["q3a_metrics"]:
        m = row.metrics
        group_cost_micros += int(getattr(m, "cost_micros", 0) or 0)
        group_clicks += int(getattr(m, "clicks", 0) or 0)
        group_impressions += int(getattr(m, "impressions", 0) or 0)
        group_conversions += float(getattr(m, "conversions", 0.0) or 0.0)
        group_all_conversions += float(getattr(m, "all_conversions", 0.0) or 0.0)
        if getattr(m, "search_impression_share", None) is not None:
            group_search_is = _pct(m.search_impression_share)
        if getattr(m, "search_rank_lost_impression_share", None) is not None:
            group_lost_rank = _pct(m.search_rank_lost_impression_share)
        if getattr(m, "top_impression_percentage", None) is not None:
            group_top_is = _pct(m.top_impression_percentage)
        if getattr(m, "absolute_top_impression_percentage", None) is not None:
            group_abs_top_is = _pct(m.absolute_top_impression_percentage)

    group_cost_eur = round(group_cost_micros / 1_000_000.0, 2)
    group_avg_cpc_eur = round(group_cost_eur / group_clicks, 2) if group_clicks else 0.0
    group_ctr_percent = round(100.0 * group_clicks / group_impressions, 2) if group_impressions else 0.0

    # Q3b: Device split on ad_group
    dev_agg: Dict[str, Dict[str, Any]] = {}
    for row in batch["q3b"]:
        dev = _enum_name(getattr(row.segments, "device", None)) or "OTHER"
        slot = dev_agg.setdefault(dev, {"cost_micros": 0, "clicks": 0, "impressions": 0, "conversions": 0.0})
        slot["cost_micros"] += int(getattr(row.metrics, "cost_micros", 0) or 0)
        slot["clicks"] += int(getattr(row.metrics, "clicks", 0) or 0)
        slot["impressions"] += int(getattr(row.metrics, "impressions", 0) or 0)
        slot["conversions"] += float(getattr(row.metrics, "conversions", 0.0) or 0.0)

    total_dev_cost = sum(v["cost_micros"] for v in dev_agg.values())
    device_split: List[DeviceSplitRow] = []
    for dev, v in sorted(dev_agg.items(), key=lambda item: -item[1]["cost_micros"]):
        c_eur = round(v["cost_micros"] / 1_000_000.0, 2)
        clk = v["clicks"]
        imp = v["impressions"]
        device_split.append(
            DeviceSplitRow(
                device=dev,
                cost_eur=c_eur,
                clicks=clk,
                impressions=imp,
                avg_cpc_eur=round(c_eur / clk, 2) if clk else 0.0,
                ctr_percent=round(100.0 * clk / imp, 2) if imp else 0.0,
                conversions=round(v["conversions"], 2),
                cost_share_pct=round(100.0 * v["cost_micros"] / total_dev_cost, 1) if total_dev_cost else 0.0,
            )
        )

    # Q2a: Full keyword roster WITHOUT date
    kw_by_id: Dict[str, KeywordBriefRow] = {}
    for row in batch["q2a"]:
        crit = row.ad_group_criterion
        cid = str(crit.criterion_id)
        qi = getattr(crit, "quality_info", None)
        pe = getattr(crit, "position_estimates", None)
        qs_val = getattr(qi, "quality_score", None) if qi else None
        qs_int = int(qs_val) if qs_val and int(qs_val) > 0 else None
        kw_by_id[cid] = KeywordBriefRow(
            criterion_id=cid,
            text=crit.keyword.text,
            match_type=_enum_name(crit.keyword.match_type) or "UNKNOWN",
            status=_enum_name(crit.status) or "UNKNOWN",
            serving_status=_enum_name(getattr(crit, "system_serving_status", None)),
            quality_score=qs_int,
            predicted_ctr=_enum_name(getattr(qi, "search_predicted_ctr", None)) if qi else None,
            ad_relevance=_enum_name(getattr(qi, "creative_quality_score", None)) if qi else None,
            landing_page_exp=_enum_name(getattr(qi, "post_click_quality_score", None)) if qi else None,
            first_page_cpc_eur=_micros_to_eur(getattr(pe, "first_page_cpc_micros", None)) if pe else None,
            top_of_page_cpc_eur=_micros_to_eur(getattr(pe, "top_of_page_cpc_micros", None)) if pe else None,
        )

    # Q2b: Keyword metrics over date window (merged into Q2a by criterion_id)
    for row in batch["q2b"]:
        cid = str(row.ad_group_criterion.criterion_id)
        if cid not in kw_by_id:
            continue
        k = kw_by_id[cid]
        c_eur = round((int(getattr(row.metrics, "cost_micros", 0) or 0)) / 1_000_000.0, 2)
        clk = int(getattr(row.metrics, "clicks", 0) or 0)
        imp = int(getattr(row.metrics, "impressions", 0) or 0)
        conv = float(getattr(row.metrics, "conversions", 0.0) or 0.0)
        k.cost_eur = round(k.cost_eur + c_eur, 2)
        k.clicks += clk
        k.impressions += imp
        k.conversions = round(k.conversions + conv, 2)
        k.avg_cpc_eur = round(k.cost_eur / k.clicks, 2) if k.clicks else 0.0

    enabled_kws = [k for k in kw_by_id.values() if k.status == "ENABLED"]
    zero_imp_count = sum(1 for k in enabled_kws if k.impressions == 0)
    rarely_served_count = sum(1 for k in enabled_kws if k.serving_status == "RARELY_SERVED")

    lp_scored = [k for k in enabled_kws if k.landing_page_exp]
    below_avg_lp_ratio = (
        round(sum(1 for k in lp_scored if k.landing_page_exp == "BELOW_AVERAGE") / len(lp_scored), 2)
        if lp_scored
        else None
    )

    top_keywords = sorted(kw_by_id.values(), key=lambda k: (-k.cost_eur, -k.clicks, -k.impressions))[:TOP_KEYWORDS_LIMIT]
    low_qs_keywords = sorted(
        [k for k in enabled_kws if k.quality_score is not None and k.quality_score <= 4],
        key=lambda k: (k.quality_score or 99, -k.cost_eur),
    )

    # Check PHRASE+EXACT duplicates inside this ad group
    matches_by_text: Dict[str, Set[str]] = defaultdict(set)
    for k in enabled_kws:
        matches_by_text[k.text.lower().strip()].add(k.match_type)
    has_phrase_exact_dupes = any({"PHRASE", "EXACT"}.issubset(ms) for ms in matches_by_text.values())

    # Q4a: RSA ads in this ad group
    enabled_ads = []
    paused_ads_count = 0
    for row in batch["q4a"]:
        st = _enum_name(row.ad_group_ad.status)
        if st == "ENABLED":
            enabled_ads.append(row.ad_group_ad)
        elif st == "PAUSED":
            paused_ads_count += 1

    # Q4b: RSA asset performance labels (LOW assets count on ENABLED ads)
    low_perf_assets = 0
    for row in batch["q4b"]:
        lbl = _enum_name(getattr(row.ad_group_ad_asset_view, "performance_label", None))
        if lbl == "LOW":
            low_perf_assets += 1

    rsa_summary = RsaBriefSummary(
        enabled_count=len(enabled_ads),
        paused_count=paused_ads_count,
        low_perf_assets_count=low_perf_assets,
    )
    if enabled_ads:
        primary = enabled_ads[0]
        ad_obj = primary.ad
        urls = list(getattr(ad_obj, "final_urls", []) or [])
        final_url = urls[0] if urls else None
        rsa_data = getattr(ad_obj, "responsive_search_ad", None)
        h_objs = list(getattr(rsa_data, "headlines", []) or [])
        d_objs = list(getattr(rsa_data, "descriptions", []) or [])
        h_texts = [getattr(h, "text", "") for h in h_objs]
        d_texts = [getattr(d, "text", "") for d in d_objs]

        h1_pinned = None
        pinned_count = 0
        for h in h_objs:
            pf = _enum_name(getattr(h, "pinned_field", None))
            if pf:
                pinned_count += 1
                if pf == "HEADLINE_1" and h1_pinned is None:
                    h1_pinned = getattr(h, "text", "")

        headlines_blob = " ".join(h_texts).lower()
        missing_top_kws = [
            k.text for k in top_keywords[:5]
            if k.status == "ENABLED" and k.cost_eur > 0 and k.text.lower() not in headlines_blob
        ]
        rsa_summary.primary_ad_id = str(ad_obj.id)
        rsa_summary.final_url = final_url
        rsa_summary.ad_strength = _enum_name(getattr(primary, "ad_strength", None))
        rsa_summary.approval_status = _enum_name(
            getattr(getattr(primary, "policy_summary", None), "approval_status", None)
        )
        rsa_summary.h1_pinned = h1_pinned
        rsa_summary.pinned_headlines_count = pinned_count
        rsa_summary.headlines = h_texts
        rsa_summary.descriptions = d_texts
        rsa_summary.missing_top_keywords_in_headlines = missing_top_kws
        rsa_summary.policy_violations = _check_rsa_policy(final_url, h_texts, d_texts)

    # Q5: Top search terms strictly for this ad_group
    st_agg: Dict[str, Dict[str, Any]] = {}
    for row in batch["q5"]:
        term = row.search_term_view.search_term
        slot = st_agg.setdefault(
            term,
            {
                "status": _enum_name(getattr(row.search_term_view, "status", None)) or "NONE",
                "cost_micros": 0,
                "clicks": 0,
                "impressions": 0,
                "conversions": 0.0,
            },
        )
        slot["cost_micros"] += int(getattr(row.metrics, "cost_micros", 0) or 0)
        slot["clicks"] += int(getattr(row.metrics, "clicks", 0) or 0)
        slot["impressions"] += int(getattr(row.metrics, "impressions", 0) or 0)
        slot["conversions"] += float(getattr(row.metrics, "conversions", 0.0) or 0.0)

    top_search_terms: List[SearchTermBriefRow] = []
    for term, v in sorted(st_agg.items(), key=lambda item: (-item[1]["cost_micros"], -item[1]["clicks"]))[
        :TOP_SEARCH_TERMS_LIMIT
    ]:
        c_eur = round(v["cost_micros"] / 1_000_000.0, 2)
        clk = v["clicks"]
        imp = v["impressions"]
        top_search_terms.append(
            SearchTermBriefRow(
                term=term,
                status=v["status"],
                cost_eur=c_eur,
                clicks=clk,
                impressions=imp,
                avg_cpc_eur=round(c_eur / clk, 2) if clk else 0.0,
                ctr_percent=round(100.0 * clk / imp, 2) if imp else 0.0,
                conversions=round(v["conversions"], 2),
            )
        )

    # Q6a: Group AD_IMAGE assets + campaign & customer extensions
    assets_summary = AssetsBriefSummary()
    for row in batch["q6_ag_assets"]:
        ft = _enum_name(row.ad_group_asset.field_type)
        if ft == "AD_IMAGE":
            fs = getattr(getattr(row.asset, "image_asset", None), "full_size", None)
            w = int(getattr(fs, "width_pixels", 0) or 0)
            h = int(getattr(fs, "height_pixels", 0) or 0)
            if w and h:
                ratio = w / h
                if 0.95 <= ratio <= 1.05:
                    assets_summary.group_square_images += 1
                elif ratio > 1.2:
                    assets_summary.group_landscape_images += 1
                if max(w, h) < LOW_RES_THRESHOLD_PX:
                    assets_summary.low_res_image_ids.append(str(row.asset.id))
            if not (getattr(row.asset, "name", None) or "").strip():
                assets_summary.unnamed_image_ids.append(str(row.asset.id))
        elif ft == "SITELINK":
            assets_summary.has_sitelinks = True
            assets_summary.ad_group_sitelink_count += 1
        elif ft == "CALLOUT":
            assets_summary.has_callouts = True
        elif ft == "STRUCTURED_SNIPPET":
            assets_summary.has_snippets = True
        elif ft == "PROMOTION":
            assets_summary.has_promotion = True
        elif ft == "PRICE":
            assets_summary.has_price = True

    for row in batch["q6_camp_assets"]:
        ft = _enum_name(row.campaign_asset.field_type)
        if ft == "AD_IMAGE":
            assets_summary.campaign_level_image_count += 1
        elif ft == "SITELINK":
            assets_summary.has_sitelinks = True
            assets_summary.campaign_sitelink_count += 1
        elif ft == "CALLOUT":
            assets_summary.has_callouts = True
        elif ft == "STRUCTURED_SNIPPET":
            assets_summary.has_snippets = True
        elif ft == "PROMOTION":
            assets_summary.has_promotion = True
        elif ft == "PRICE":
            assets_summary.has_price = True

    for row in batch["q6_cust_assets"]:
        ft = _enum_name(row.customer_asset.field_type)
        if ft == "SITELINK":
            assets_summary.has_sitelinks = True
        elif ft == "CALLOUT":
            assets_summary.has_callouts = True
        elif ft == "STRUCTURED_SNIPPET":
            assets_summary.has_snippets = True
        elif ft == "PROMOTION":
            assets_summary.has_promotion = True
        elif ft == "PRICE":
            assets_summary.has_price = True

    # Q6b: Cross-group cannibalization inside the same campaign
    my_kw_texts = {k.text.lower().strip() for k in enabled_kws}
    cross_conflicts: List[str] = []
    seen_conflicts: Set[Tuple[str, str]] = set()
    for row in batch["q6_cross"]:
        other_ag_id = str(row.ad_group.id)
        if other_ag_id == req.ad_group_id:
            continue
        other_text = row.ad_group_criterion.keyword.text.lower().strip()
        other_match = _enum_name(row.ad_group_criterion.keyword.match_type) or ""
        other_ag_name = row.ad_group.name
        conflict_key = None
        if other_text in my_kw_texts:
            conflict_key = (other_text, other_ag_name)
            msg = f"'{other_text}' [{other_match}] also ENABLED in '{other_ag_name}'"
        elif other_match == "PHRASE" and any(other_text in mine and other_text != mine for mine in my_kw_texts):
            conflict_key = (other_text, other_ag_name)
            msg = f"PHRASE '{other_text}' in '{other_ag_name}' overlaps this group's keywords"
        else:
            msg = ""
        if conflict_key and conflict_key not in seen_conflicts:
            seen_conflicts.add(conflict_key)
            cross_conflicts.append(msg)

    # Deterministic diagnostic flags
    flags: List[str] = []
    if camp_status == "ENABLED" and _is_expired_end_date(end_date_time, today):
        flags.append("EXPIRED_END_DATE")
    if dirty_networks:
        flags.append("DIRTY_NETWORKS")
    if cpc_ceiling_eur is not None:
        if any(
            k.first_page_cpc_eur is not None and k.first_page_cpc_eur > cpc_ceiling_eur
            for k in enabled_kws
        ):
            flags.append("CEILING_BELOW_FIRST_PAGE")
        if group_clicks > 0 and group_avg_cpc_eur >= 0.90 * cpc_ceiling_eur and (group_lost_rank or 0.0) > 40.0:
            flags.append("CEILING_CAPPED_RANK_LOSS")
    if below_avg_lp_ratio is not None and below_avg_lp_ratio >= 0.5:
        flags.append("LP_BELOW_AVERAGE")
    if low_qs_keywords:
        flags.append("LOW_QS_KEYWORDS")
    if enabled_kws and (rarely_served_count / len(enabled_kws)) >= 0.4:
        flags.append("LOW_SEARCH_VOLUME_BLOAT")
    if has_phrase_exact_dupes:
        flags.append("PHRASE_EXACT_DUPLICATES")
    if enabled_kws and not any(k.match_type == "EXACT" for k in enabled_kws):
        flags.append("ZERO_EXACT_KEYWORDS")
    if cross_conflicts:
        flags.append("CROSS_GROUP_CANNIBALIZATION")
    if any(t.status == "NONE" and t.clicks >= 3 for t in top_search_terms[:5]):
        flags.append("UNHARVESTED_TOP_TERMS")
    mobile_row = next((d for d in device_split if d.device == "MOBILE"), None)
    if mobile_row and mobile_row.cost_share_pct >= 75.0:
        flags.append("MOBILE_HEAVY_SPEND")
    if rsa_summary.enabled_count == 0:
        flags.append("NO_ACTIVE_RSA")
    elif rsa_summary.enabled_count > 1:
        flags.append("DUPLICATE_ACTIVE_RSA")
    if rsa_summary.approval_status and rsa_summary.approval_status not in (
        "APPROVED", "APPROVED_LIMITED", "AREA_OF_INTEREST_ONLY"
    ):
        flags.append("AD_POLICY_ISSUE")
    if rsa_summary.low_perf_assets_count > 0 or rsa_summary.pinned_headlines_count > 2:
        flags.append("RSA_LOW_PERFORMING_ASSETS")
    if rsa_summary.missing_top_keywords_in_headlines:
        flags.append("MISSING_TOP_KEYWORDS_IN_RSA")
    if rsa_summary.policy_violations:
        flags.append("RSA_POLICY_RULE_BREACH")
    if assets_summary.campaign_level_image_count > 0:
        flags.append("CAMPAIGN_IMAGE_POLLUTION")
    if assets_summary.group_square_images == 0 or assets_summary.group_landscape_images == 0:
        flags.append("MISSING_IMAGE_RATIO")
    if assets_summary.low_res_image_ids:
        flags.append("LOW_RES_IMAGES")
    if assets_summary.unnamed_image_ids:
        flags.append("UNNAMED_OR_LEGACY_IMAGES")
    if assets_summary.ad_group_sitelink_count > 0 and assets_summary.campaign_sitelink_count > 0:
        flags.append("AD_GROUP_SITELINK_OVERRIDE")
    if not (assets_summary.has_sitelinks and assets_summary.has_callouts and assets_summary.has_snippets):
        flags.append("MISSING_EXTENSIONS")
    if group_clicks >= 50 and group_all_conversions == 0:
        flags.append("ZERO_CONVERSIONS_HIGH_CLICKS")

    return AdGroupAuditBrief(
        campaign_id=req.campaign_id,
        campaign_name=camp.name,
        campaign_status=camp_status,
        ad_group_id=req.ad_group_id,
        ad_group_name=ag_name,
        ad_group_status=ag_status,
        days=req.days,
        date_range=date_range,
        daily_budget_eur=daily_budget_eur,
        cpc_ceiling_eur=cpc_ceiling_eur,
        end_date_time=end_date_time,
        campaign_lost_to_budget_pct=camp_lost_budget,
        group_search_is_pct=group_search_is,
        group_lost_to_rank_pct=group_lost_rank,
        group_top_is_pct=group_top_is,
        group_abs_top_is_pct=group_abs_top_is,
        group_cost_eur=group_cost_eur,
        group_clicks=group_clicks,
        group_impressions=group_impressions,
        group_avg_cpc_eur=group_avg_cpc_eur,
        group_ctr_percent=group_ctr_percent,
        group_conversions=round(group_conversions, 2),
        group_all_conversions=round(group_all_conversions, 2),
        enabled_keywords_count=len(enabled_kws),
        zero_impression_keywords_count=zero_imp_count,
        rarely_served_keywords_count=rarely_served_count,
        below_avg_lp_ratio=below_avg_lp_ratio,
        flags=flags,
        device_split=device_split,
        top_keywords=top_keywords,
        low_qs_keywords=low_qs_keywords,
        top_search_terms=top_search_terms,
        cross_group_conflicts=cross_conflicts,
        rsa=rsa_summary,
        assets=assets_summary,
    )


_SCORECARD_NOISE_FLAGS = {"MOBILE_HEAVY_SPEND", "CEILING_CAPPED_RANK_LOSS"}


@handle_google_ads_errors
def get_campaign_audit_scorecard(
    req: CampaignAuditScorecardRequest, customer_id: str = CUSTOMER_ID
) -> CampaignAuditScorecard:
    """Read-only campaign-wide scorecard across all ENABLED ad groups (dynamic N, single trace_id)."""
    t_total = time.perf_counter()
    client = get_ads_client()
    ga_service = client.get_service("GoogleAdsService")

    q_groups = f"""
        SELECT ad_group.id, ad_group.name
        FROM ad_group
        WHERE campaign.id = {req.campaign_id}
          AND ad_group.status = 'ENABLED'
    """
    enabled_groups = [
        (str(row.ad_group.id), str(row.ad_group.name))
        for row in ga_service.search(customer_id=customer_id, query=q_groups)
    ]

    def _audit_group(gid: str, gname: str) -> CampaignScorecardRow:
        t0 = time.perf_counter()
        sub = get_ad_group_audit_brief(
            AdGroupAuditBriefRequest(campaign_id=req.campaign_id, ad_group_id=gid, days=req.days),
            customer_id=customer_id,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if not sub.success or sub.data is None:
            return CampaignScorecardRow(
                ad_group_id=gid,
                ad_group_name=gname,
                actionable_flags=["AUDIT_BRIEF_ERROR"],
                brief_ms=elapsed_ms,
            )
        b = sub.data
        actionable = [f for f in b.flags if f not in _SCORECARD_NOISE_FLAGS]
        return CampaignScorecardRow(
            ad_group_id=gid,
            ad_group_name=b.ad_group_name,
            final_url=b.rsa.final_url,
            cost_eur=b.group_cost_eur,
            clicks=b.group_clicks,
            impressions=b.group_impressions,
            ctr_percent=b.group_ctr_percent,
            avg_cpc_eur=b.group_avg_cpc_eur,
            lost_to_rank_pct=b.group_lost_to_rank_pct,
            below_avg_lp_ratio=b.below_avg_lp_ratio,
            actionable_flags=actionable,
            brief_ms=elapsed_ms,
        )

    rows: List[CampaignScorecardRow] = []
    if enabled_groups:
        with ThreadPoolExecutor(max_workers=min(4, len(enabled_groups))) as pool:
            futs = [
                pool.submit(contextvars.copy_context().run, _audit_group, gid, gname)
                for gid, gname in enabled_groups
            ]
            for fut in futs:
                rows.append(fut.result())

    rows.sort(
        key=lambda r: (
            -len([f for f in r.actionable_flags if f != "LP_BELOW_AVERAGE"]),
            -r.cost_eur,
        )
    )
    return CampaignAuditScorecard(
        campaign_id=req.campaign_id,
        days=req.days,
        groups_count=len(rows),
        total_cost_eur=round(sum(r.cost_eur for r in rows), 2),
        total_clicks=sum(r.clicks for r in rows),
        total_ms=round((time.perf_counter() - t_total) * 1000.0, 1),
        groups=rows,
    )
