# Google Ads MCP server: manage your ad account with an AI agent, one ready tool per task and budget caps in code

**Manage your Google Ads account with Claude or another AI agent, without letting the model guess API calls. Every tool is a
finished task, such as "audit this ad group" or "change the daily budget", and code checks the budget and bid limits, including a daily cap
for the whole account.**

If you connect an agent to raw Google Ads API access, it has to write the queries, pick the fields and put many small calls in the
right order. Each of these steps is a place where a model can make something up. Here that work is already done in Python: the
agent picks the task and fills in a few checked parameters.

This is a complete, self-hosted Google Ads management tool with guardrails: 68 tools, 10 step-by-step playbooks, your own business rules, and a log and trace of
every call. It works alongside the GA4 of your site, so the agent sees both the ads and what visitors do after the click. It is
not tied to any shop or industry. Your accounts, sites, countries and forbidden words live in one settings file.

**Use this when:**

- you are looking for a tool to manage a Google Ads account with an AI agent, not only to read reports
- you tried an agent with raw API or query access, and it guessed fields, IDs or the order of steps
- you want an AI audit of your Google Ads account: wasted spend, weak ads, missing negative keywords
- you want to change budgets, bids, keywords and ads from a chat, within fixed limits
- you want to check that Merchant Center is ready and create a Shopping campaign (always created paused)
- you want the agent to show what is missing in a campaign, an ad group or an ad before it starts spending
- you want to combine ad data, landing pages and GA4 in one analysis
- you need an audit log and tracing: what the agent changed, how long it took, and what was changed outside of it

**Not for you if** you want a hosted service without setup, or a built-in approval step before every single change.

Jump to: [why one tool per task](#why-one-tool-per-task-instead-of-raw-google-ads-api-access) ·
[install](#how-to-connect-google-ads-to-claude-code) · [budget protection](#how-it-stops-an-ai-agent-from-overspending) ·
[Google Ads with GA4](#how-to-analyze-google-ads-together-with-ga4-and-landing-pages) ·
[tracing](#how-to-trace-what-the-ai-agent-did) ·
[all 68 tools](#all-68-tools) · [FAQ](#faq) · [get help with the setup](#want-it-set-up-for-your-account)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Model Context Protocol](https://img.shields.io/badge/MCP-server-green.svg)](https://modelcontextprotocol.io)

## Why one tool per task instead of raw Google Ads API access

| Task | With raw API or query access, the agent has to | With this server, the agent calls |
|---|---|---|
| Find problems in an ad group | write and combine about 14 queries on keywords, search terms, impression share, ads and assets | `get_ad_group_audit_brief` |
| Start a Search campaign | create the budget, campaign, countries, languages, schedule, ad group and keywords in the right order | `create_search_campaign` |
| Block a useless search term | choose the match type and build the request | `add_negative_keywords` |
| Check if Shopping can start | compare Google Ads with Merchant Center | `check_shopping_readiness` |
| Raise the CPC ceiling | work out a new value and hope it is sensible | `step_bid_threshold`, 0.05 EUR per call |

What this gives you:

- **Less to make up.** There is no free-form query tool. The format of IDs, the amounts and the ad texts are checked before a request goes to Google.
- **Answers ready for a decision.** The audit tools calculate the numbers and flag the problems in code, so the model has
  less arithmetic to do.
- **The right order.** The playbooks tell the agent which tools to use for a task, and in which order.

The model can still choose the wrong task or draw a wrong conclusion. That is what the limits, the log and the permission prompts
of your AI client are for.

## How the agent sees what is still missing

A Google Ads campaign has a lot of parts to fill in: budget, bids, countries, keywords, 15 headlines, 4 descriptions, sitelinks,
images, negative keywords. An agent that doesn't see a gap will tell you that everything is ready. So the server checks each
level in code and names what is missing:

| Level | What it reports | Tool |
|---|---|---|
| Campaign | wrong setup, very low budget, no CPC ceiling, weak list of negative keywords | `audit_campaign_4level_shield` |
| Ad group | no exact keywords, useful search terms not added yet, keywords that compete with another group | `get_ad_group_audit_brief` |
| Ad | how many headlines and descriptions are missing, top keywords not used in the ad | both tools above |
| Assets | missing sitelinks, images, callouts, snippets and promotions | `get_campaign_assets_overview` |
| Shopping | what blocks the start, in Google Ads and in Merchant Center | `check_shopping_readiness` |

It also stops unfinished work: `set_ad_group_status` refuses to switch on an ad group without an active keyword and an active ad, and says
which one is missing. A half-built group can't quietly spend your budget this way.

## What you can ask

- "Audit my Search campaigns and show the ad groups that waste the most money."
- "Find search terms with clicks and no conversions and suggest negative keywords."
- "Where do I lose impression share: budget or rank?"
- "Is my shop ready for Google Shopping? What is missing in Merchant Center?"
- "What changed in the account this week, and was every change logged?"

## How to connect Google Ads to Claude Code

**1. Get Google Ads API access.** You no longer need a developer token: Google
[retired them in September 2026](https://developers.google.com/google-ads/api/docs/api-policy/developer-token).

- [Enable the Google Ads API](https://developers.google.com/google-ads/api/docs/oauth/cloud-project#enable-api) in your Google
  Cloud project. This gives access to test accounts.
- For a real account, apply for
  [Explorer access](https://developers.google.com/google-ads/api/docs/api-policy/access-levels#explorer-access) in the same project.
  Keyword ideas, search volumes and invoices need Basic access.
- Create an OAuth client of the type "Desktop app" and
  [get a refresh token](https://developers.google.com/google-ads/api/docs/client-libs/python/authentication#single-user-tokens).

**2. Install the server**
```bash
git clone https://github.com/Azhy34/safe-google-ads-mcp.git
cd safe-google-ads-mcp
python -m venv .venv
source .venv/bin/activate                           # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                # OAuth client, refresh token, account ID
cp config/policy.json config/policy.local.json      # your rules; both files are ignored by git
```

**3. Connect your AI client.** Claude Code:
```bash
claude mcp add safe-google-ads -- /absolute/path/to/safe-google-ads-mcp/.venv/bin/python /absolute/path/to/safe-google-ads-mcp/server.py
```
This adds it to the current project. Add `--scope user` after `mcp add` to use it in all projects. To remove it:
`claude mcp remove safe-google-ads`.

Claude Desktop, Cursor and other clients:
```json
{
  "mcpServers": {
    "safe-google-ads": {
      "command": "/absolute/path/to/safe-google-ads-mcp/.venv/bin/python",
      "args": ["/absolute/path/to/safe-google-ads-mcp/server.py"]
    }
  }
}
```
On Windows the path of Python is `.venv\Scripts\python.exe`. In JSON, write each backslash twice.

**4. Try it:** "Run the preflight check, then audit my campaigns." The check looks for errors and for changes made outside the
server. If it finds something, the agent shows it to you and waits for your OK.

Your own rules go into `config/policy.local.json`, every key is explained in [docs/POLICY.md](docs/POLICY.md). The Merchant Center
tools also need the Google Cloud CLI and a service account that may read your Merchant Center
(`account.merchant_service_account`).

## How it stops an AI agent from overspending

A prompt such as "be careful with the budget" is a request. These are checks in code, and a request that breaks one is
refused before it reaches Google:

| Action | Limit |
|---|---|
| All enabled campaigns together | 100 EUR a day in total by default; you set the number in the policy file |
| Change the daily budget of one campaign | 1 to 100 EUR |
| Create a campaign | daily budget 1 to 50 EUR, CPC ceiling 0.10 to 3.00 EUR |
| Move the CPC ceiling (Maximize Clicks) | 0.05 EUR per call, always between 0.10 and 3.00 EUR |
| Set an ad group bid (Manual CPC only) | 0.05 to 3.00 EUR |
| Audience bid adjustment | 0.1x to 10x. It multiplies the bid, so the final bid can be above 3.00 EUR |
| New Shopping campaign | always created paused |
| New Search campaign | paused unless the agent asks for "enabled" |
| Your own rules (policy file) | allowed sites for assets, URL rules for ads, banned words in sitelinks, callouts and edited headlines, countries that `set_campaign_location` may add |
| Start of a session | account tools refuse to work until the log check has passed |

Example: two campaigns are running with 40 EUR and 30 EUR a day, and the agent tries to raise the first one to 90 EUR. This is
the answer it gets (from a test account with made-up data):

```text
ACCOUNT_BUDGET_CAP: The daily budgets of all enabled campaigns would be 120.00 EUR (now 70.00 EUR),
above the account cap of 100.00 EUR. Nothing was changed. Lower or pause another campaign, or let
the owner raise ads.max_account_daily_budget_eur in the policy file.
```

**What it does not do:**

- There is no approval step inside the server. Keep the permission prompts of your AI client on for tools that change
  the account.
- Some tools have a dry run (Shopping campaigns, dates, renaming, promotions, images, headline pinning). Budget changes
  and switching a campaign on or off take effect at once.
- `auto_fix_collisions_and_dupes` pauses all duplicate keywords it finds in one call, without a preview.
- The account cap counts daily budgets, not money already spent. On a single day Google may spend up to twice a daily budget.
  Campaigns with a total budget for a fixed period are not counted.
- The cap stops this server. It can't stop a person or another tool from raising a budget in Google Ads.
- Limits are written for accounts in EUR.

## How to analyze Google Ads together with GA4 and landing pages

Your site most likely has GA4 already. Google Ads shows what you pay for, GA4 shows what people do after the click. Connect
both to the same agent: this server for the ads, and Google's
[google-analytics-mcp](https://github.com/googleanalytics/google-analytics-mcp) for the GA4 reports.

| Question | Where the answer comes from |
|---|---|
| Which ad groups and search terms spend the most? | this server |
| Which keywords have a landing page that Google rates below average? | this server |
| Which conversion goals come from GA4? | this server |
| Do visitors from these ads stay, scroll and buy? | GA4 server |
| Does the page promise the same as the ad? | the agent opens the page, if your client can browse |
| What to change: negative keywords, ad text, bid, budget? | the agent decides, this server applies it within the limits |

Example: "Take the five ad groups with the highest cost, compare them with the engagement of their landing pages in GA4, and
suggest what to fix first."

## How to trace what the AI agent did

An AI agent can say "done" when nothing was changed. These checks show what really happened:

- **Audit log:** every tool call goes to `logs/audit.jsonl` with its arguments, status and duration. For
  changes it also keeps the result. Secrets are removed.
- **Tracing:** each call has a W3C trace id. With Google Cloud set up (optional), Cloud Trace shows how long Google Ads took
  and how long the server took.
- **Reconciliation:** `verify_changes_logged` compares the log with Google's own change history, so a change made by hand or by
  another script stands out.
- **Read-back:** after a change of a daily budget, a campaign or ad group status, campaign dates, names, headlines or images,
  the tool reads the object from Google again. The agent reports what Google saved, not what it asked for.
- **Order of work:** `evaluate_agent_process` checks that the agent read before it changed something, and verified after.

Details and an example trace: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## All 68 tools

33 tools only read, 35 change the account.

### Find out where the money goes

| Tool | What it does | Changes the account |
|---|---|---|
| `get_campaign_audit_scorecard` | Scores every active ad group of a campaign and ranks them by spend and problems. Start here. | no |
| `get_ad_group_audit_brief` | Full diagnosis of one ad group in one call: keywords, search terms, impression share, ads, assets, conflicts. | no |
| `audit_campaign_4level_shield` | Checks a campaign on four levels (budget, ad groups, ads, negative keywords) and gives a score from 0 to 100%. | no |
| `get_daily_performance` | Impressions, clicks and cost by day and weekday for each campaign. | no |
| `get_impression_share_loss` | Shows how many impressions you lose, and whether the reason is budget or ad rank. | no |
| `mine_search_terms_and_harvest_negatives` | Finds search terms that cost money without conversions and suggests negative keywords. Changes nothing. | no |
| `audit_geo_physical_locations` | Finds clicks from countries you don't deliver to. | no |
| `fetch_google_ai_recommendations` | Lists Google's own recommendations, for reading only. | no |
| `search_keyword_ideas` | Keyword ideas with search volume from Keyword Planner. | no |
| `get_change_history` | Who changed what in the account during the last 1 to 30 days. | no |

### Campaigns, budgets and bids

| Tool | What it does | Changes the account |
|---|---|---|
| `get_campaigns` | Lists campaigns with daily budget, bidding strategy and CPC ceiling. | no |
| `get_campaign_details` | Budget, delivery and bidding settings of one campaign. | no |
| `get_campaign_targeting_overview` | Countries, languages, ad schedule, devices and networks of a campaign. | no |
| `create_search_campaign` | Creates a Search campaign with an ad group and keywords, paused by default. | yes |
| `toggle_campaign_status` | Switches a campaign on or off. Refuses to switch on above the account cap. | yes |
| `set_campaign_daily_budget` | Changes the daily budget, from 1 to 100 EUR and within the account cap. | yes |
| `step_bid_threshold` | Moves the CPC ceiling of a Maximize Clicks campaign by 0.05 EUR. | yes |
| `set_campaign_location` | Switches one country on or off. The last country can't be removed. | yes |
| `set_campaign_dates` | Sets or clears the start and end dates. | yes |
| `rename_campaign` | Renames a campaign and refuses a name that already exists. | yes |

### Ad groups and keywords

| Tool | What it does | Changes the account |
|---|---|---|
| `get_ad_groups` | Lists ad groups with their bids and status. | no |
| `get_ad_group_keywords` | Keywords with Quality Score, match type, expected CTR and ad relevance. | no |
| `create_ad_group` | Creates an ad group, with keywords if you give them. | yes |
| `add_ad_group_keywords` | Adds exact or phrase match keywords. | yes |
| `set_keyword_status` | Pauses or enables one keyword. | yes |
| `set_ad_group_status` | Pauses or enables an ad group, but never pauses the last active one. | yes |
| `set_ad_group_cpc_bid` | Sets the bid of an ad group in Manual CPC campaigns, from 0.05 to 3.00 EUR. | yes |
| `set_ad_group_audience_targeting` | Adds audiences, for example for remarketing, to target or only to observe. | yes |
| `auto_fix_collisions_and_dupes` | Pauses duplicate keywords that compete with your priority campaign. | yes |

### Responsive search ads

| Tool | What it does | Changes the account |
|---|---|---|
| `get_campaign_ads` | Lists the ads with all headlines and descriptions. | no |
| `deploy_golden_rsa` | Creates or edits an ad with 15 headlines and 4 descriptions and checks lengths and your URL rules. | yes |
| `pin_rsa_headline2` | Replaces one or two headlines and pins them to position 2. A dry run by default. | yes |
| `unpin_rsa_headline2` | Reverses the pinning. A dry run by default. | yes |
| `set_ad_status` | Pauses or enables an ad, but never pauses the only active one of a group. | yes |

### Negative keywords

| Tool | What it does | Changes the account |
|---|---|---|
| `add_negative_keywords` | Adds negative keywords to a campaign. | yes |
| `remove_negative_keyword` | Removes a negative keyword. | yes |
| `apply_negative_shield` | Adds a ready list for German, French or Spanish. You can edit the lists in the policy file. | yes |
| `sync_shared_negative_list` | Keeps one shared negative list in sync across campaigns. | yes |

### Images, sitelinks and other assets

| Tool | What it does | Changes the account |
|---|---|---|
| `get_campaign_assets_overview` | Shows which asset types a campaign has and which are missing. | no |
| `get_assets_associations` | Shows which assets are linked to the account, a campaign or an ad group. | no |
| `get_assets_performance` | Impressions, clicks, CTR, cost and Google's rating for each asset. | no |
| `get_assets_diversity` | Scores how complete your set of assets is. | no |
| `get_campaign_images` | Lists the images of the account with previews. | no |
| `create_image_asset` | Takes an image from your site, crops it to the right ratio and uploads it. | yes |
| `preview_sitelink_assets` | Shows what sitelinks would be created. Changes nothing. | no |
| `create_sitelink_assets` | Creates sitelinks to allowed hosts only and links them to a campaign. | yes |
| `create_callout_assets` | Creates callouts without duplicates. | yes |
| `create_structured_snippet_asset` | Creates a structured snippet with one of Google's headers. | yes |
| `create_promotion_asset` | Creates a promotion with a discount, a code and dates. | yes |
| `create_price_asset` | Creates a price list asset. | yes |
| `sync_price_extension` | Replaces the old price list of a campaign with a new one. | yes |
| `link_asset_to_entity` | Links an existing asset to the account, a campaign or an ad group. | yes |
| `unlink_asset_from_entity` | Removes that link. The asset stays. | yes |

### Google Shopping and Merchant Center

| Tool | What it does | Changes the account |
|---|---|---|
| `check_shopping_readiness` | Tells you whether you can start Shopping ads and what blocks you, in Google Ads and in Merchant Center. | no |
| `check_merchant_center_link` | Checks the link between Google Ads and Merchant Center. | no |
| `create_shopping_campaign` | Creates a Standard Shopping campaign for the products you choose, always paused. | yes |
| `set_shopping_product_selection` | Changes which products an ad group advertises. | yes |

### Conversions and invoices

| Tool | What it does | Changes the account |
|---|---|---|
| `check_enhanced_conversions_status` | Checks Enhanced Conversions and lists your conversion goals, including the ones linked to GA4. | no |
| `set_conversion_action_goal` | Makes a conversion primary or secondary, which steers Smart Bidding. | yes |
| `upload_click_conversion` | Uploads offline conversions, such as a paid order. Email and phone are hashed first. | yes |
| `get_google_ads_invoices` | Gets the official Google Ads invoices. | no |
| `get_demand_gen_currency_floor` | Shows the minimum budget for Demand Gen campaigns in a currency. | no |

### Control over the agent

| Tool | What it does | Changes the account |
|---|---|---|
| `preflight_log_check` | The first step of every session: looks for errors and changes made outside the server. The other account tools wait for it. | no |
| `verify_changes_logged` | Compares Google's change history with the server's log and shows changes that are not in it. | no |
| `evaluate_agent_process` | Checks whether the agent worked in the right order, for example read before changing. | no |
| `analyze_tool_health` | Errors, slow calls and unusual patterns of the server itself. | no |
| `get_cloud_logs` | Reads the online log, if you set up Google Cloud Logging. | no |
| `get_cloud_trace` | Shows where the time of one call went, if you set up Cloud Trace. | no |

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
negative keywords with a propose and confirm step (as of December 2026). There the agent writes the queries itself. Here each
tool is a finished task: ready-made audits, new campaigns, budgets, bids and ads, checked against your business rules. You can
use both.

**Are 68 tools too many for an agent?**
Each tool is named after a task, and the playbooks name the few tools that one job needs. If your client lets you switch
tools off, keep only the groups you use, for example the audit tools.

**Does this stop hallucinations?**
Not completely. It takes away the places where they do the most damage: invented fields, malformed IDs and amounts outside
the limits. A valid ID of the wrong campaign still gets through, so read the permission prompt before you approve a change.
More on the topic: [how to measure and reduce the AI hallucination rate](https://azhyshchev.de/articles/ai-hallucination-rate-llm-evaluation/).

**Can I only audit and change nothing?**
There is no read-only switch. Deny the tools that change the account in the permission settings of your AI client.

**Does it work with Google Shopping and Merchant Center?**
Yes. It checks the link, the feed label and the approved products, and then creates a Standard Shopping campaign, paused.

**What does it cost?**
The server is free (MIT). You pay for your AI client and for your ads.

**Does it send my data anywhere?**
It calls the Google APIs and answers your AI client, so the model provider of that client sees the results. The online log
in Google Cloud is off until you configure it.

## Want it set up for your account?

The code is free, and you can do everything yourself with this README. If you'd rather have it set up with you, I can
connect your account, write your business rules, add GA4 and show your team how to work with it.

[Book a 30-minute call](https://calendly.com/azhyshchev/30min) or [write to me](https://azhyshchev.de/contact/).

## Articles about this project

- [Google Ads MCP: safe AI agent setup](https://azhyshchev.de/articles/google-ads-mcp-ai-agent/) (English)
- [Google Ads Kosten senken mit KI-Agent](https://azhyshchev.de/de/artikel/google-ads-kosten-ki-agent/) (Deutsch)
- [One control panel for every ad channel you run](https://azhyshchev.de/articles/ai-google-ads-management/) (English)
- [AI hallucination rate: how to measure and reduce it](https://azhyshchev.de/articles/ai-hallucination-rate-llm-evaluation/) (English)
- [The project on my LinkedIn profile](https://www.linkedin.com/in/azhyshchev/details/projects/)

## Tests

```bash
pip install pytest
python -m unittest discover -s tests
```
The 349 tests run offline with a fictional advertiser and never touch your account.

## More

- [Architecture, tracing and benchmarks](docs/ARCHITECTURE.md)
- [Business policy](docs/POLICY.md)
- [Changelog](CHANGELOG.md)
- For masking secrets in your own Python logs and tracing your own agents:
  [agent-observability-logging](https://github.com/Azhy34/agent-observability-logging)

## License

MIT License. Created by [Mykhail Azhyshchev](https://azhyshchev.de).
