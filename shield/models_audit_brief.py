"""Pydantic V2 contracts for the read-only get_ad_group_audit_brief macro tool.

Neutral by design: zero advertiser-specific business values so the module exports cleanly
to open-source repositories.
"""
from typing import List, Optional
from pydantic import BaseModel, Field


class AdGroupAuditBriefRequest(BaseModel):
    campaign_id: str = Field(..., pattern=r"^\d{1,20}$", description="Numeric ID of the campaign")
    ad_group_id: str = Field(..., pattern=r"^\d{1,20}$", description="Numeric ID of the ad group")
    days: int = Field(default=30, ge=1, le=90, description="Lookback window in days (1-90, default 30)")


class KeywordBriefRow(BaseModel):
    criterion_id: str
    text: str
    match_type: str
    status: str
    serving_status: Optional[str] = None
    cost_eur: float = 0.0
    clicks: int = 0
    impressions: int = 0
    avg_cpc_eur: float = 0.0
    conversions: float = 0.0
    quality_score: Optional[int] = None
    predicted_ctr: Optional[str] = None
    ad_relevance: Optional[str] = None
    landing_page_exp: Optional[str] = None
    first_page_cpc_eur: Optional[float] = None
    top_of_page_cpc_eur: Optional[float] = None


class SearchTermBriefRow(BaseModel):
    term: str
    status: str = "NONE"
    cost_eur: float = 0.0
    clicks: int = 0
    impressions: int = 0
    avg_cpc_eur: float = 0.0
    ctr_percent: float = 0.0
    conversions: float = 0.0


class DeviceSplitRow(BaseModel):
    device: str
    cost_eur: float = 0.0
    clicks: int = 0
    impressions: int = 0
    avg_cpc_eur: float = 0.0
    ctr_percent: float = 0.0
    conversions: float = 0.0
    cost_share_pct: float = 0.0


class RsaBriefSummary(BaseModel):
    enabled_count: int = 0
    paused_count: int = 0
    primary_ad_id: Optional[str] = None
    final_url: Optional[str] = None
    ad_strength: Optional[str] = None
    approval_status: Optional[str] = None
    h1_pinned: Optional[str] = None
    pinned_headlines_count: int = 0
    low_perf_assets_count: int = 0
    headlines: List[str] = Field(default_factory=list)
    descriptions: List[str] = Field(default_factory=list)
    missing_top_keywords_in_headlines: List[str] = Field(default_factory=list)
    policy_violations: List[str] = Field(default_factory=list)


class AssetsBriefSummary(BaseModel):
    group_square_images: int = 0
    group_landscape_images: int = 0
    low_res_image_ids: List[str] = Field(default_factory=list)
    unnamed_image_ids: List[str] = Field(default_factory=list)
    campaign_level_image_count: int = 0
    ad_group_sitelink_count: int = 0
    campaign_sitelink_count: int = 0
    has_sitelinks: bool = False
    has_callouts: bool = False
    has_snippets: bool = False
    has_promotion: bool = False
    has_price: bool = False


class AdGroupAuditBrief(BaseModel):
    campaign_id: str
    campaign_name: str
    campaign_status: str
    ad_group_id: str
    ad_group_name: str
    ad_group_status: str
    days: int
    date_range: str
    daily_budget_eur: float = 0.0
    cpc_ceiling_eur: Optional[float] = None
    end_date_time: Optional[str] = None
    campaign_lost_to_budget_pct: Optional[float] = None
    group_search_is_pct: Optional[float] = None
    group_lost_to_rank_pct: Optional[float] = None
    group_top_is_pct: Optional[float] = None
    group_abs_top_is_pct: Optional[float] = None
    group_cost_eur: float = 0.0
    group_clicks: int = 0
    group_impressions: int = 0
    group_avg_cpc_eur: float = 0.0
    group_ctr_percent: float = 0.0
    group_conversions: float = 0.0
    group_all_conversions: float = 0.0
    enabled_keywords_count: int = 0
    zero_impression_keywords_count: int = 0
    rarely_served_keywords_count: int = 0
    below_avg_lp_ratio: Optional[float] = None
    flags: List[str] = Field(default_factory=list)
    device_split: List[DeviceSplitRow] = Field(default_factory=list)
    top_keywords: List[KeywordBriefRow] = Field(default_factory=list)
    low_qs_keywords: List[KeywordBriefRow] = Field(default_factory=list)
    top_search_terms: List[SearchTermBriefRow] = Field(default_factory=list)
    cross_group_conflicts: List[str] = Field(default_factory=list)
    rsa: RsaBriefSummary = Field(default_factory=RsaBriefSummary)
    assets: AssetsBriefSummary = Field(default_factory=AssetsBriefSummary)


class CampaignAuditScorecardRequest(BaseModel):
    campaign_id: str = Field(..., pattern=r"^\d{1,20}$", description="Numeric ID of the campaign")
    days: int = Field(default=30, ge=1, le=90, description="Lookback window in days (1-90, default 30)")


class CampaignScorecardRow(BaseModel):
    ad_group_id: str
    ad_group_name: str
    final_url: Optional[str] = None
    cost_eur: float = 0.0
    clicks: int = 0
    impressions: int = 0
    ctr_percent: float = 0.0
    avg_cpc_eur: float = 0.0
    lost_to_rank_pct: Optional[float] = None
    below_avg_lp_ratio: Optional[float] = None
    actionable_flags: List[str] = Field(default_factory=list)
    brief_ms: float = 0.0


class CampaignAuditScorecard(BaseModel):
    campaign_id: str
    days: int
    groups_count: int = 0
    total_cost_eur: float = 0.0
    total_clicks: int = 0
    total_ms: float = 0.0
    groups: List[CampaignScorecardRow] = Field(default_factory=list)
