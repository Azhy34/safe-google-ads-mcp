import re
from typing import List, Optional, Literal
from pydantic import BaseModel, Field, field_validator, model_validator

from core import policy

DKI_PATTERN = re.compile(r"\{keyword:([^}]*)\}", re.IGNORECASE)

def display_length(text: str) -> int:
    """Length Google checks against the limit: {KeyWord:default} counts as its default text only."""
    return len(DKI_PATTERN.sub(lambda m: m.group(1), text))

class HeadlineAsset(BaseModel):
    text: str = Field(..., description="Headline text as stored by Google (may contain {KeyWord:...} syntax)")
    pinned_field: Optional[str] = Field(None, description="Pinned position: HEADLINE_1, HEADLINE_2, HEADLINE_3")
    asset_performance_label: Optional[str] = Field(None, description="Google performance label: PENDING, LEARNING, GOOD, BEST, LOW")
    approval_status: Optional[str] = Field(None, description="Policy status: APPROVED, DISAPPROVED, UNDER_REVIEW")

class DescriptionAsset(BaseModel):
    text: str = Field(..., description="Description text as stored by Google")
    pinned_field: Optional[str] = Field(None, description="Pinned position: DESCRIPTION_1, DESCRIPTION_2")
    asset_performance_label: Optional[str] = Field(None, description="Google performance label: PENDING, LEARNING, GOOD, BEST, LOW")
    approval_status: Optional[str] = Field(None, description="Policy status: APPROVED, DISAPPROVED, UNDER_REVIEW")

class GoogleRSAAdRecord(BaseModel):
    id: str = Field(..., description="Unique RSA Ad ID")
    resource_name: Optional[str] = Field(None, description="Resource name")
    ad_group_id: str = Field(..., description="Parent Ad Group ID")
    status: Literal["ENABLED", "PAUSED", "REMOVED"] = Field(..., description="Serving status")
    headlines: List[HeadlineAsset] = Field(default_factory=list, description="RSA Headlines (Target: 15)")
    descriptions: List[DescriptionAsset] = Field(default_factory=list, description="RSA Descriptions (Target: 4)")
    final_urls: List[str] = Field(default_factory=list, description="Landing page URLs with coupon")
    approval_status: str = Field(default="UNKNOWN", description="Overall policy approval status")

class DeployGoldenRSARequest(BaseModel):
    ad_group_id: str = Field(..., pattern=r"^\d+$", description="Target Ad Group ID")
    ad_id: Optional[str] = Field(
        default=None,
        pattern=r"^\d+$",
        description="Optional existing RSA Ad ID to update in-place via AdService. If omitted and the Ad Group already has an ENABLED RSA, that existing RSA is updated in-place automatically."
    )
    final_url: str = Field(..., description="Destination landing URL; the URL rules of the business policy (ads.url_rules) apply to it")
    headlines: List[str] = Field(..., min_length=15, max_length=15, description="MUST contain EXACTLY 15 headlines (<=30 chars each); headlines[0] must equal pinned_h1_dki")
    descriptions: List[str] = Field(..., min_length=4, max_length=4, description="MUST contain EXACTLY 4 descriptions (<=90 chars each)")
    pinned_h1_dki: str = Field(..., description="Headline 1 pinned with Dynamic Keyword Insertion, e.g. {KeyWord:Premium Running Shoes}")
    path1: Optional[str] = Field(default_factory=lambda: policy.display_paths()[0], max_length=15, description="Display URL Path 1 (max 15 chars)")
    path2: Optional[str] = Field(default_factory=lambda: policy.display_paths()[1], max_length=15, description="Display URL Path 2 (max 15 chars)")

    @field_validator("final_url")
    def validate_url_policy(cls, v):
        for rule in policy.url_rules():
            if rule.host_contains not in v.lower():
                continue
            if rule.require_query and rule.require_query not in v:
                raise ValueError(rule.message or f"final_url on {rule.host_contains} must include '{rule.require_query}' (policy ads.url_rules)")
            if rule.forbid_query and rule.forbid_query in v:
                raise ValueError(rule.message or f"final_url on {rule.host_contains} must not include '{rule.forbid_query}' (policy ads.url_rules)")
        return v

    @field_validator("pinned_h1_dki")
    def validate_dki_syntax(cls, v):
        if not DKI_PATTERN.search(v):
            raise ValueError(f"MANDATORY DKI STANDARD: Headline 1 must use dynamic insertion syntax '{{KeyWord:...}}', got '{v}'")
        if display_length(v) > 30:
            raise ValueError(f"DKI Headline default text exceeds 30 characters: '{v}' ({display_length(v)} chars)")
        return v

    @field_validator("headlines")
    def validate_headlines_length(cls, v):
        for i, h in enumerate(v, 1):
            if display_length(h) > 30:
                raise ValueError(f"Headline #{i} exceeds 30 character limit: '{h}' ({display_length(h)} chars)")
        return v

    @field_validator("descriptions")
    def validate_descriptions_length(cls, v):
        for i, d in enumerate(v, 1):
            if display_length(d) > 90:
                raise ValueError(f"Description #{i} exceeds 90 character limit: '{d}' ({display_length(d)} chars)")
        return v

    @model_validator(mode="after")
    def validate_h1_matches_dki(self):
        # headlines[0] is the slot pinned to HEADLINE_1, so it must be the DKI headline itself
        if self.headlines[0] != self.pinned_h1_dki:
            raise ValueError(f"headlines[0] must equal pinned_h1_dki '{self.pinned_h1_dki}', got '{self.headlines[0]}'")
        for rule in policy.url_rules():
            if rule.host_contains not in self.final_url.lower():
                continue
            for label, texts in (("headline", self.headlines), ("description", self.descriptions)):
                for text in texts:
                    for word in rule.forbid_text:
                        if word.upper() in text.upper():
                            raise ValueError(f"{rule.message or 'policy ads.url_rules'}: remove '{word}' from {label} '{text}'")
        return self


class HeadlineSwap(BaseModel):
    remove_headline: str = Field(..., min_length=1, description="Exact text of a headline the ad has now (copy it from get_campaign_ads)")
    new_headline: str = Field(..., min_length=1, description="Text that takes its slot, pinned to HEADLINE_2 (<=30 chars); equal to remove_headline = only pin it")

    @field_validator("new_headline")
    def validate_new_headline(cls, v):
        if v != v.strip():
            raise ValueError(f"new_headline must not start or end with a space: '{v}'")
        if "{" in v or "}" in v:
            raise ValueError(f"new_headline must be plain text, no keyword insertion or customizer: '{v}'")
        if len(v) > 30:
            raise ValueError(f"new_headline exceeds 30 character limit: '{v}' ({len(v)} chars)")
        return v


class PinRsaHeadline2Request(BaseModel):
    ad_group_id: str = Field(..., pattern=r"^\d+$", description="Ad Group ID of the RSA ad")
    ad_id: str = Field(..., pattern=r"^\d+$", description="RSA Ad ID (from get_campaign_ads)")
    swaps: List[HeadlineSwap] = Field(..., min_length=1, max_length=2, description="1 or 2 headlines to replace; the new ones are pinned to HEADLINE_2 and rotate there")
    dry_run: bool = Field(True, description="True (default) reads the ad and returns the plan; nothing is written")

    @model_validator(mode="after")
    def validate_swaps_are_distinct(self):
        for label, texts in (("remove_headline", [s.remove_headline for s in self.swaps]),
                             ("new_headline", [s.new_headline for s in self.swaps])):
            if len({t.casefold() for t in texts}) != len(texts):
                raise ValueError(f"{label} repeats inside swaps: {texts}")
        return self


class UnpinRsaHeadline2Request(PinRsaHeadline2Request):
    """Same shape as the pin request: remove_headline is a text pinned to HEADLINE_2, new_headline the text that returns unpinned."""
    swaps: List[HeadlineSwap] = Field(..., min_length=1, max_length=2, description="1 or 2 headlines pinned to HEADLINE_2; the new_headline texts take their slots without any pin (equal texts = only unpin)")


class AdStatusUpdateRequest(BaseModel):
    ad_group_id: str = Field(..., pattern=r"^\d+$", description="Ad Group ID of the RSA ad")
    ad_id: str = Field(..., pattern=r"^\d+$", description="RSA Ad ID (from get_campaign_ads)")
    enabled: bool = Field(..., description="True to ENABLE, False to PAUSE")
