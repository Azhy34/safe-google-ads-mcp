---
name: google-ads-campaign-auditor
description: Standard operating procedure (SOP) for running 4-level holistic campaign quality audits and diagnosing performance bottlenecks via Safe Google Ads FastMCP.
---

# Google Ads 4-Level Campaign Quality Auditor

This skill defines the autonomous agent workflow for conducting deterministic 4-level campaign audits on Google Ads search campaigns without risking production state.

## Core Audit Workflow

### Step 0: Mandatory Preflight Gate Check
Before calling any diagnostic or mutation tool, verify system health:
```python
preflight_log_check()
```
- If verdict is `ATTENTION`, surface anomalies to the human operator before proceeding.
- If verdict is `OK`, the execution gate opens.

### Step 1: Two-Stage Low-Token Audit Engine (Preferred)
For multi-group campaigns, start with a single parallel scorecard call to triage every enabled ad group without exhausting context:
```python
get_campaign_audit_scorecard(campaign_id="<CAMPAIGN_ID>", days=30)
```
Then drill down **only** into flagged ad groups using the parallelized 14-query deep brief (includes inline RSA headlines/descriptions, low-QS keywords, search terms, cross-group conflicts, and asset flags such as `AD_GROUP_SITELINK_OVERRIDE`, `UNNAMED_OR_LEGACY_IMAGES`, and `ZERO_EXACT_KEYWORDS`):
```python
get_ad_group_audit_brief(campaign_id="<CAMPAIGN_ID>", ad_group_id="<AD_GROUP_ID>", days=30)
```

### Step 1b: Execute 4-Level Shield Facade (Structural Score)
Call the transactional facade tool when you need the 0–100 structural compliance score:
```python
audit_campaign_4level_shield(campaign_id="<CAMPAIGN_ID>")
```

The facade inspects four critical levels in a single transaction:
1. **Level 1 (Bidding Strategy):** Validates strategy alignment (e.g., `TARGET_SPEND` with bounded CPC ceilings).
2. **Level 2 (Ad Group Structure & Keywords):** Checks keyword match types, status, and duplication across groups.
3. **Level 3 (Responsive Search Ads):** Verifies that active ads meet the strict 15-headline and 4-description matrix, checks Ad Strength, and applies the URL rules of the business policy (`ads.url_rules`, for example a required coupon parameter on one host).
4. **Level 4 (Negative Keywords & Waste Shield):** Verifies attached negative keyword lists to prevent search term cannibalization.

### Step 2: Interpreting Audit Verdicts
- **PASS (100/100):** Campaign is perfectly optimized and meets all enterprise quality shields.
- **NEEDS_REVIEW (< 100):** Inspect the `deductions` array:
  - If missing headlines/descriptions: invoke `google-ads-rsa-writer` skill.
  - If missing negative keywords: invoke `google-ads-search-terms-miner` skill.
  - If bid ceiling suboptimal: invoke `google-ads-bid-ladder` skill.

### Step 2b: Check what each ad group shows (assets)
The audit scores the campaign. To see what a single ad group actually shows, read its assets with the narrow filters (an unfiltered
`get_assets_associations()` covers the whole account and is too large for one answer):
```python
get_assets_associations(level="AD_GROUP", ad_group_id="<AD_GROUP_ID>", field_type="AD_IMAGE")
get_assets_associations(level="CAMPAIGN", campaign_id="<CAMPAIGN_ID>", field_type="SITELINK")
```
Missing images: `google-ads-image-assets`. A country leak in the clicks: `google-ads-geo-targeting`.

### Step 3: Observability Verification
Query the W3C trace breakdown to verify latency and upstream gRPC call count:
```python
get_cloud_trace(trace_id="<TRACE_ID>")
```
