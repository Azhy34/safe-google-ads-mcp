---
name: google-ads-search-terms-miner
description: Standard operating procedure for mining search terms, correlating spend with GA4 engagement, and harvesting negative keywords to eliminate ad budget leaks.
---

# Google Ads Search Terms Mining & Negative Keyword Harvesting

Autonomous agent playbook for identifying low-intent search queries, cross-referencing spend against GA4 on-site engagement, and deploying negative keyword shields.

## Core Mining Workflow

### Step 1: Harvest Search Terms & Costs
Fetch recent search queries triggered by broad/phrase match keywords:
```python
mine_search_terms_and_harvest_negatives(
    campaign_id="<CAMPAIGN_ID>",
    days=30
)
```

### Step 2: GA4 Cross-Referencing & Leak Detection
This server does not read GA4. If a GA4 MCP server is connected to the same agent (for example Google's
`googleanalytics/google-analytics-mcp`), ask it for engagement by landing page and search term; otherwise skip the
engagement check and say so. Evaluate:
- **Cost > 10.00 EUR with 0 conversions:** Flag for immediate review.
- **Average Session Duration < 10 seconds (GA4 Bounce):** Indicates mismatch between user search intent and landing page copy.
- **Irrelevant Modifier Infiltration:** Terms containing competitor names, free download keywords, DIY tutorials, or wholesale intents.

### Step 3: Deploy Negative Keyword Shields
Add discovered waste terms to the campaign-level negative keyword list:
```python
add_negative_keywords(
    campaign_id="<CAMPAIGN_ID>",
    keywords=["cheap", "free download", "diy tutorial"]
)
```

### Step 4: Verify Shield Application
Confirm that the negative keyword shield is active and blocking unwanted search queries:
```python
audit_campaign_4level_shield(campaign_id="<CAMPAIGN_ID>")
```
