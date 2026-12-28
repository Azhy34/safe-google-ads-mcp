# Google Ads MCP server: let Claude audit and manage your campaigns, with guardrails

**Ask your AI assistant what is wasting money in your Google Ads account, then let it fix the problem within limits that
are checked by code, not by the prompt.**

**Use this when:**

- you want Claude to audit your Google Ads campaigns, ad groups, ads and search terms
- you want to add negative keywords, change bids or rewrite responsive search ads from a chat
- you want to check that Merchant Center is ready and create a Shopping campaign (always created paused)
- you want an AI agent to work under your rules: allowed domains, banned words, budget and bid limits
- you need a log of every change the agent made

**Not for you if** you want a hosted service without setup, or a built-in approval step before every single change.

Self-hosted Python server with 68 tools for Claude Code, Claude Desktop, Cursor and other MCP clients. You use your own
Google Ads API access, and your credentials stay on your machine.

Jump to: [install](#how-to-connect-google-ads-to-claude-code) · [limits](#how-it-stops-an-ai-agent-from-overspending) ·
[tools](#what-can-it-do-68-tools) · [FAQ](#faq)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Model Context Protocol](https://img.shields.io/badge/MCP-server-green.svg)](https://modelcontextprotocol.io)

## What you can ask

- "Audit my Search campaigns and show the ad groups that waste the most money."
- "Find search terms with clicks and no conversions and suggest negative keywords."
- "Where do I lose impression share: budget or rank?"
- "Is my shop ready for Google Shopping? What is missing in Merchant Center?"
- "What changed in the account this week, and was every change logged?"

## How to connect Google Ads to Claude Code

**1. Get Google Ads API access:** a [developer token](https://developers.google.com/google-ads/api/docs/get-started/dev-token)
and [OAuth credentials](https://developers.google.com/google-ads/api/docs/oauth/overview) with a refresh token.

**2. Install the server**
```bash
git clone https://github.com/Azhy34/safe-google-ads-mcp.git
cd safe-google-ads-mcp
pip install -r requirements.txt
cp .env.example .env                                # fill in your credentials
cp config/policy.json config/policy.local.json      # your rules; both files are ignored by git
```

**3. Connect your AI client.** Claude Code:
```bash
claude mcp add safe-google-ads -- python /absolute/path/to/safe-google-ads-mcp/server.py
```
Claude Desktop, Cursor and other clients:
```json
{
  "mcpServers": {
    "safe-google-ads": {
      "command": "python",
      "args": ["/absolute/path/to/safe-google-ads-mcp/server.py"]
    }
  }
}
```
If you installed the packages in a virtual environment, use the full path of its `python`.

**4. Try it:** "Run the preflight check, then audit my campaigns." Every key of the policy file is explained in
[docs/POLICY.md](docs/POLICY.md).

## How it stops an AI agent from overspending

A prompt such as "be careful with the budget" is a request. These are checks in code, and a request that breaks one is
refused before it reaches Google:

| Action | Limit |
|---|---|
| Change a daily budget | 1 to 100 EUR |
| Create a campaign | daily budget 1 to 50 EUR, CPC ceiling 0.10 to 3.00 EUR |
| Move the CPC ceiling (Maximize Clicks) | 0.05 EUR per call, always between 0.10 and 3.00 EUR |
| Set an ad group bid (Manual CPC only) | 0.05 to 3.00 EUR |
| New Shopping campaign | always created paused |
| New Search campaign | paused unless the agent asks for "enabled" |
| Your own rules | allowed hosts, URL rules, banned words, target countries (policy file) |
| Start of a session | account tools refuse to work until the log check has passed |

**What it does not do:**

- There is no approval step inside the server. Keep the permission prompts of your AI client on for tools that change
  the account.
- Some tools have a dry run (Shopping campaigns, dates, renaming, promotions, images, headline pinning). Budget changes
  and switching a campaign on or off take effect at once.
- The limits apply to one call. Nothing caps the number of calls or the total of several budgets.
- Limits are written for accounts in EUR.

Every call is written to `logs/audit.jsonl` with secrets removed. `verify_changes_logged` compares this log with the change
history of Google Ads, so you also see changes that were made outside the server.

## What can it do? 68 tools

| Operational Level | Key MCP Tools | Responsibilities |
|---|---|---|
| **🚦 Gate & Health** | `preflight_log_check`, `analyze_tool_health` | Mandatory pre-flight lock; anomaly & error spike audit. |
| **📢 Campaigns & Bids** | `create_search_campaign`, `create_shopping_campaign`, `set_shopping_product_selection`, `set_campaign_location`, `set_campaign_dates`, `rename_campaign`, `get_campaigns`, `get_campaign_details`, `get_campaign_assets_overview`, `get_campaign_targeting_overview`, `step_bid_threshold`, `set_campaign_daily_budget`, `toggle_campaign_status` | Search & Shopping campaign creation (networks, ad schedule and geo from your policy); the Maximize Clicks CPC ceiling moves by `±0.05 EUR` per call; country on/off, start/end dates, guarded renaming, and product partition tree selection. |
| **👥 Groups & Keywords** | `create_ad_group`, `add_ad_group_keywords`, `get_ad_groups`, `get_ad_group_keywords`, `set_keyword_status`, `set_ad_group_status`, `set_ad_group_cpc_bid`, `set_ad_group_audience_targeting`, `auto_fix_collisions_and_dupes` | Hub & Spoke ad group deployment, positive exact/phrase keyword batches, audience `TARGETING`/`OBSERVATION` configuration, cross-group collision fixer, and guarded group status switching. |
| **✍️ RSA Ads & Facades** | `get_campaign_ads`, `deploy_golden_rsa`, `pin_rsa_headline2`, `unpin_rsa_headline2`, `set_ad_status` | **Smart Facade:** Enforces 15 headlines & 4 descriptions, Dynamic Keyword Insertion (DKI), guarded Headline-2 pinning/unpinning, in-place mutation via `AdService.mutate_ads`, and status toggles with last-active ad safeguards. |
| **🧩 Google Assets** | `create_price_asset`, `create_image_asset`, `create_promotion_asset`, `get_assets_associations`, `get_campaign_images`, `sync_price_extension`, `preview_sitelink_assets`, `create_sitelink_assets`, `create_callout_assets`, `create_structured_snippet_asset`, `link_asset_to_entity`, `unlink_asset_from_entity`, `get_assets_diversity`, `get_assets_performance` | Price, Sitelink, Callout, Structured Snippet, and Promotion extensions with policy shields, read-back checks, and asset performance labeling; own-site images cropped to 1.91:1 / 1:1 and linked per ad group as `AD_IMAGE`. |
| **🧹 Negative Shields** | `apply_negative_shield`, `sync_shared_negative_list`, `mine_search_terms_and_harvest_negatives`, `add_negative_keywords`, `remove_negative_keyword` | E-commerce waste harvesting, multi-country negative keyword sets, and atomic shared negative list sync. |
| **🎯 Conversions & Tracking** | `check_enhanced_conversions_status`, `set_conversion_action_goal`, `upload_click_conversion` | Enhanced Conversions audit (Customer Data Terms, DMA compliance), Primary/Secondary goal steering for Smart Bidding, and hashed offline conversion upload. |
| **💳 Billing & Merchant Link** | `get_google_ads_invoices`, `check_merchant_center_link`, `check_shopping_readiness`, `audit_geo_physical_locations`, `get_demand_gen_currency_floor` | Official PDF invoices retrieval, Merchant Center product link audits, physical geo leakage discovery, and currency budget floors. Two-sided Shopping readiness (Ads + Merchant Center). |
| **📈 Analytics & Audit Engine** | `get_campaign_audit_scorecard`, `get_ad_group_audit_brief`, `audit_campaign_4level_shield`, `fetch_google_ai_recommendations`, `get_daily_performance`, `get_impression_share_loss`, `search_keyword_ideas` | Parallel W3C-traced campaign scorecards across all enabled ad groups, 14-query ad-group deep briefs with inline RSA & flag detection, 4-level shields, Google AI recommendations audit, Keyword Planner discovery, and Search Impression Share loss tracking. |
| **🔭 Observability** | `get_cloud_logs`, `get_cloud_trace`, `verify_changes_logged`, `get_change_history`, `evaluate_agent_process` | Cloud Logging inspection, W3C trace breakdown, compact reconciliation (`-99.7%` tokens), and process evals. |

## Built-in skills

The server also delivers 10 playbooks (Agent Skills) over MCP, so you don't copy them into each client. They tell the
agent how to do a task step by step; the tools and limits above do the work.

| Skill Name | SOP Path | Playbook Description |
|---|---|---|
| **🛡️ Campaign Auditor & Low-Token Engine** | [`skills/google-ads-campaign-auditor/`](skills/google-ads-campaign-auditor/SKILL.md) | Two-stage low-token audit flow (`get_campaign_audit_scorecard` → `get_ad_group_audit_brief`), Preflight gate checks, and 4-level structural quality scoring (100/100). |
| **🪜 Deterministic Bid Ladder** | [`skills/google-ads-bid-ladder/`](skills/google-ads-bid-ladder/SKILL.md) | Stepping CPC bid ceilings strictly by `±0.05 EUR` on `TARGET_SPEND` campaigns with Impression Share guards. |
| **✍️ 15/4 Golden RSA Writer** | [`skills/google-ads-rsa-writer/`](skills/google-ads-rsa-writer/SKILL.md) | Enforces 15 headlines, 4 descriptions, Dynamic Keyword Insertion (DKI) pinned to Position 1, and atomic rotation. |
| **🏢 Hub & Spoke Ad Groups** | [`skills/google-ads-hub-and-spoke-adgroups/`](skills/google-ads-hub-and-spoke-adgroups/SKILL.md) | Structuring consolidated Search campaigns into focused Hub & Spoke ad groups with dedicated category landings. |
| **🎯 Conversion Tracking & Goals** | [`skills/google-ads-conversion-tracking/`](skills/google-ads-conversion-tracking/SKILL.md) | Enhanced Conversions audit, steering Smart Bidding via Primary/Secondary goals, and offline conversion uploads. |
| **🔍 Search Terms & GA4 Miner** | [`skills/google-ads-search-terms-miner/`](skills/google-ads-search-terms-miner/SKILL.md) | Cross-referencing ad spend with GA4 on-site engagement to harvest negative keywords and eliminate budget leaks. |
| **🛒 Shopping Campaigns** | [`skills/google-ads-shopping-campaigns/`](skills/google-ads-shopping-campaigns/SKILL.md) | Feed-based Standard Shopping: readiness on both sides, deliberate product choice, dry run, creation always paused, verification. |
| **🖼️ Image Assets** | [`skills/google-ads-image-assets/`](skills/google-ads-image-assets/SKILL.md) | Own-site images per ad group: dry-run the crop, create once, link as `AD_IMAGE`, read back with narrow filters. |
| **🌍 Geo Targeting** | [`skills/google-ads-geo-targeting/`](skills/google-ads-geo-targeting/SKILL.md) | Targeting overview, budget-leak audit, country on/off without ever leaving a campaign with no location. |
| **🎛️ FastMCP Manager & Orchestrator** | [`skills/google-ads-mcp-manager/`](skills/google-ads-mcp-manager/SKILL.md) | Master multi-level orchestrator: 5-stage lifecycle, 4 account invariants, tool extension protocol, and watchdog SOP rules. |

## FAQ

**Can Claude change my Google Ads campaigns?**
Yes. Through this server it can create Search and Shopping campaigns, change budgets and bids, edit ads, add negative
keywords and switch campaigns on or off, within the limits above.

**How is it different from Google's official Google Ads MCP server?**
[Google's server](https://github.com/googleads/google-ads-mcp) runs any GAQL query and can change assets, labels and
negative keywords with a propose and confirm step (as of December 2026). This one has ready-made audits, also creates
campaigns and changes budgets, bids and ads, and checks your business rules. You can use both.

**Can I only audit and change nothing?**
There is no read-only switch. Deny the tools that change the account in the permission settings of your AI client.

**Does it work with Google Shopping and Merchant Center?**
Yes. It checks the link, the feed label and the approved products, and then creates a Standard Shopping campaign, paused.

**What does it cost?**
The server is free (MIT). You pay for your AI client and for your ads.

**Does it send my data anywhere?**
It calls the Google APIs and answers your AI client, so the model provider of that client sees the results. The online log
in Google Cloud is off until you configure it.

## Tests

```bash
pip install pytest
python -m unittest discover -s tests
```
The 320 tests run offline with a fictional advertiser and never touch your account.

## More

- [Architecture, tracing and benchmarks](docs/ARCHITECTURE.md)
- [Business policy](docs/POLICY.md)
- [Changelog](CHANGELOG.md)
- For masking secrets in your own Python logs and tracing your own agents:
  [agent-observability-logging](https://github.com/Azhy34/agent-observability-logging)

## License

MIT License. Created by [Mykhail Azhyshchev](https://azhyshchev.de).
