# 🛡️ Safe Google Ads MCP Server — Automated Google Ads Campaign Analysis & Optimization
> **Production-grade FastMCP server for Google Ads API automation, campaign auditing, and PPC optimization.** Empowers autonomous AI agents (Claude Code, Antigravity, Cursor, and any MCP client) to safely analyze, audit, and optimize live Search & Shopping campaigns with **68 purpose-built tools**, a **parallel low-token campaign audit engine**, **two-layer deterministic Pydantic shields**, **Skills over MCP (SEP-2640)**, **320 offline tests**, and **W3C distributed tracing**.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Tests: 320 Passing](https://img.shields.io/badge/tests-320%20offline%20passing-brightgreen.svg)](#6-run-the-offline-test-suite)
[![FastMCP](https://img.shields.io/badge/Protocol-Model%20Context%20Protocol-green.svg)](https://modelcontextprotocol.io)
[![Skills over MCP](https://img.shields.io/badge/Skills%20over%20MCP-SEP--2640-purple.svg)](core/skills_provider.py)
[![Observability: W3C Trace](https://img.shields.io/badge/Tracing-W3C%20Distributed%20Trace-orange.svg)](https://www.w3.org/TR/trace-context/)

**What you can automate safely:** multi-group Google Ads campaign performance analysis, Impression Share & Quality Score diagnostics, automated negative keyword harvesting, guarded `±0.05 EUR` CPC bid stepping, 15/4 Responsive Search Ad (RSA) optimization, Shopping feed readiness & product selection, and full post-change audit log reconciliation.

---

## ⚡ The Problem: Why Direct MCP Connection is a Hallucination

Most agent demos assume a naive architecture: `LLM ➔ Generic MCP ➔ Production API`.

In high-stakes enterprise domains like advertising, this pattern is dangerous:
1. **Unbounded Financial Blast Radius:** An unconstrained agent can step a bid by 5.00 EUR instead of 0.05 EUR, or mutate 5 campaigns simultaneously, burning monthly budgets in minutes.
2. **Context Window Exhaustion:** Exposing Google's 500+ raw gRPC methods bloats prompt context by 30,000+ tokens, inducing hallucinated arguments and non-deterministic tool picking.
3. **The "AI Black Box" Fallacy:** Over standard stdio transports, client-level OpenTelemetry context is dropped. When a tool call times out or fails, engineers have zero visibility into whether the delay came from local Python logic, DNS, or Google's upstream servers.

> **Google’s official Google Ads MCP server is strictly read-only for this exact reason.** 
> To grant an autonomous agent write capabilities, you must insert an **enforced deterministic boundary**.

---

## 🏗️ High-Level Architecture

```text
┌────────────────────────────────────────────────────────────────────────┐
│             AI Agent Client (Claude Code / Antigravity / Cursor)        │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ 1. tools/call (JSON-RPC over stdio)
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│             Safe Google Ads FastMCP Gateway Server (server.py)         │
│                                                                        │
│   [ LAYER 1: Two-Layer Pydantic Execution Shield (shield/) ]           │
│   • Input boundary validation: Bounded bid ceilings (0.10 - 3.00 EUR)  │
│   • Fixed stepping increments (±0.05 EUR strictly enforced)             │
│   • Bad input is cut off early: returns REQUEST_REJECTED (0 API cost)  │
│                                                                        │
│   [ PREFLIGHT GATEKEEPER (shield/preflight.py) ]                       │
│   • Ad tools refuse execution until preflight_log_check passes         │
│   • Audits tool health, unlogged manual changes & process anomalies    │
│                                                                        │
│   [ LAYER 2: W3C Distributed Tracing & gRPC Interceptor ]              │
│   • Generates autonomous session_id & W3C trace_id per execution       │
│   • Custom gRPC Client Interceptor captures upstream Google request_id │
│   • Measures exact latency breakdown: Upstream API vs Local Code       │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ 2. Mutate / Query Stream (gRPC v24)
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│              Google Ads API v24 (Google Cloud Infrastructure)           │
│   CampaignService • AdGroupService • AssetService • CriterionService   │
└────────────────────────────────────────────────────────────────────────┘
```

---

## ⚡ Benchmark: Parallel Low-Token Google Ads Campaign Audit Engine (`1.3.0`)

Auditing a multi-group Search campaign with naive sequential tool calls requires 10–15 round-trips and 40K+ tokens of raw JSON. In `1.3.0`, two parallelized Smart Facades eliminate both bottlenecks while preserving full W3C parent/child trace propagation (`contextvars.copy_context()` across `ThreadPoolExecutor` workers):

| Capability | Before (Sequential / Raw) | After (`1.3.0` Parallel Facade) | Impact |
|---|---|---|---|
| **Single Ad Group Deep Brief** (`get_ad_group_audit_brief`) | `9,876 ms` (`DEGRADED`) across 14 sequential GAQL calls | **`1,846 ms` (`HEALTHY`)** via `ThreadPoolExecutor(max_workers=8)` with 14 parented W3C child spans | **5.35× faster** |
| **Full Campaign Triage** (`get_campaign_audit_scorecard`) | Manual loop across every enabled group (~90s, 30K+ tokens) | **`5.57 s`** dynamic fan-out across 9 enabled groups (`max_workers=4`, single `trace_id`, `~3 KB` inline) | **~16× faster** |
| **Audit Log Reconciliation** (`verify_changes_logged`) | Full matched call dump (~8,000+ lines) | Compact default (`include_matched=False`) + `matched_calls_count` | **−99.7% tokens** |

### 🔬 Deep-Dive: Real-Time W3C Trace Breakdown (`get_cloud_trace`)

Below is a live distributed trace extracted via `get_cloud_trace` showing complete sub-millisecond execution observability for a single Smart Facade call (`audit_campaign_4level_shield`).

Notice how the single high-level tool coordinates **4 distinct upstream gRPC queries** to Google Ads API while tracking exact network latency vs local execution overhead:

```text
Parent Tool Span: tools/call audit_campaign_4level_shield [3378.7 ms]
├── 1. GoogleAdsService/Search (Campaign Level)           [1334.6 ms] ━━━━━━━━━━━━
├── 2. GoogleAdsService/Search (AdGroups & Bids)          [ 375.4 ms]             ━━━━
├── 3. GoogleAdsService/Search (RSAs & 15/4 Matrix)       [ 838.0 ms]                 ━━━━━━━━
└── 4. GoogleAdsService/Search (Negative Keywords Shield) [ 397.3 ms]                         ━━━━
```

### Sanitized Trace Payload (`get_cloud_trace`):
```json
{
  "trace_id": "a30661d140600f1b54cde6c3d1fc8cc1",
  "total_ms": 3378.7,
  "google_ads_api_calls": 4,
  "google_ads_api_ms": 2945.3,
  "own_code_ms": 433.4,
  "latency_breakdown": {
    "network_grpc_wait": "87.2%",
    "local_fastmcp_shield": "12.8%"
  },
  "spans": [
    {
      "span_id": "9f42e8ddf09f0132",
      "parent_span_id": null,
      "name": "tools/call audit_campaign_4level_shield",
      "duration_ms": 3378.7,
      "labels": {
        "tool": "audit_campaign_4level_shield",
        "action_type": "READ",
        "gcp.project_id": "safe-ads-prod",
        "operator": "[REDACTED]",
        "session_id": "20261019T141746Z-7acf",
        "sla_status": "DEGRADED"
      }
    },
    {
      "span_id": "c13ea22dda5f6e88",
      "parent_span_id": "9f42e8ddf09f0132",
      "name": "GoogleAdsService/Search (Campaign Level)",
      "duration_ms": 1334.6,
      "labels": { "rpc.system": "grpc", "rpc.grpc.status_code": "0" }
    },
    {
      "span_id": "ce45cd75502167c2",
      "parent_span_id": "9f42e8ddf09f0132",
      "name": "GoogleAdsService/Search (AdGroups & Bids)",
      "duration_ms": 375.4,
      "labels": { "rpc.system": "grpc", "rpc.grpc.status_code": "0" }
    },
    {
      "span_id": "3aac0efda8cd5253",
      "parent_span_id": "9f42e8ddf09f0132",
      "name": "GoogleAdsService/Search (RSAs & 15/4 Matrix)",
      "duration_ms": 838.0,
      "labels": { "rpc.system": "grpc", "rpc.grpc.status_code": "0" }
    },
    {
      "span_id": "47f195265a727044",
      "parent_span_id": "9f42e8ddf09f0132",
      "name": "GoogleAdsService/Search (Negative Keywords Shield)",
      "duration_ms": 397.3,
      "labels": { "rpc.system": "grpc", "rpc.grpc.status_code": "0" }
    }
  ]
}
```

---

## 🧰 68 Custom FastMCP Tools Catalog

The tools mirror Google Ads operational hierarchy, split into granular objects and transactional Smart Facades:

| Operational Level | Key MCP Tools | Responsibilities |
|---|---|---|
| **🚦 Gate & Health** | `preflight_log_check`, `analyze_tool_health` | Mandatory pre-flight lock; anomaly & error spike audit. |
| **📢 Campaigns & Bids** | `create_search_campaign`, `create_shopping_campaign`, `set_shopping_product_selection`, `set_campaign_location`, `set_campaign_dates`, `rename_campaign`, `get_campaigns`, `get_campaign_details`, `step_bid_threshold`, `set_campaign_daily_budget`, `toggle_campaign_status` | Automated Search & Shopping campaign creation with clean networks, dayparting & criteria; CPC ceilings stepped strictly by `±0.05 EUR`; country on/off, start/end dates, guarded renaming, and product partition tree selection. |
| **👥 Groups & Keywords** | `create_ad_group`, `add_ad_group_keywords`, `get_ad_groups`, `get_ad_group_keywords`, `set_keyword_status`, `set_ad_group_status`, `set_ad_group_audience_targeting`, `auto_fix_collisions_and_dupes` | Hub & Spoke ad group deployment, positive exact/phrase keyword batches, audience `TARGETING`/`OBSERVATION` configuration, cross-group collision fixer, and guarded group status switching. |
| **✍️ RSA Ads & Facades** | `get_campaign_ads`, `deploy_golden_rsa`, `pin_rsa_headline2`, `unpin_rsa_headline2`, `set_ad_status` | **Smart Facade:** Enforces 15 headlines & 4 descriptions, Dynamic Keyword Insertion (DKI), guarded Headline-2 pinning/unpinning, in-place mutation via `AdService.mutate_ads`, and status toggles with last-active ad safeguards. |
| **🧩 Google Assets** | `create_price_asset`, `create_image_asset`, `create_promotion_asset`, `get_assets_associations`, `get_campaign_images`, `sync_price_extension`, `preview_sitelink_assets`, `create_sitelink_assets`, `create_callout_assets`, `create_structured_snippet_asset`, `link_asset_to_entity`, `unlink_asset_from_entity`, `get_assets_diversity`, `get_assets_performance` | Price, Sitelink, Callout, Structured Snippet, and Promotion extensions with policy shields, read-back checks, and asset performance labeling; own-site images cropped to 1.91:1 / 1:1 and linked per ad group as `AD_IMAGE`. |
| **🧹 Negative Shields** | `apply_negative_shield`, `sync_shared_negative_list`, `mine_search_terms_and_harvest_negatives`, `add_negative_keywords`, `remove_negative_keyword` | E-commerce waste harvesting, multi-country negative keyword sets, and atomic shared negative list sync. |
| **🎯 Conversions & Tracking** | `check_enhanced_conversions_status`, `set_conversion_action_goal`, `upload_click_conversion` | Enhanced Conversions audit (Customer Data Terms, DMA compliance), Primary/Secondary goal steering for Smart Bidding, and hashed offline conversion upload. |
| **💳 Billing & Merchant Link** | `get_google_ads_invoices`, `check_merchant_center_link`, `check_shopping_readiness`, `audit_geo_physical_locations`, `get_demand_gen_currency_floor` | Official PDF invoices retrieval, Merchant Center product link audits, physical geo leakage discovery, and currency budget floors. Two-sided Shopping readiness (Ads + Merchant Center). |
| **📈 Analytics & Audit Engine** | `get_campaign_audit_scorecard`, `get_ad_group_audit_brief`, `audit_campaign_4level_shield`, `fetch_google_ai_recommendations`, `get_daily_performance`, `get_impression_share_loss`, `search_keyword_ideas` | Parallel W3C-traced campaign scorecards across all enabled ad groups, 14-query ad-group deep briefs with inline RSA & flag detection, 4-level shields, Google AI recommendations audit, Keyword Planner discovery, and Search Impression Share loss tracking. |
| **🔭 Observability** | `get_cloud_logs`, `get_cloud_trace`, `verify_changes_logged`, `evaluate_agent_process` | Cloud Logging inspection, W3C trace breakdown, compact reconciliation (`-99.7%` tokens), and process evals. |

---

## 🧠 Skills over MCP: Autonomous Agent Playbooks (`skills/` + `core/skills_provider.py`)

While MCP tools provide the **execution layer** (the hands), these bundled Agent Skills provide the **deterministic business playbook** (the brain).

Built on the **Skills over MCP (SEP-2640)** standard via [`core/skills_provider.py`](core/skills_provider.py), **you no longer need to duplicate or copy skill folders per client** (`.claude/skills/`, `.agent/skills/`, `.cursor/rules/`). Connecting this MCP server automatically delivers all 10 playbooks and 12 reference docs to **any MCP-compatible agent** using progressive disclosure:
- **Level 1 (Discovery):** Compact skill catalog injected into `InitializeResult.instructions` + full SEP-2640 manifest (`uri`, `frontmatter`, SHA-256 digests) at `skill://_index.json`.
- **Level 2 & 3 (On-demand loading):** Every `SKILL.md` and `references/*.md` is exposed as a read-only MCP Resource (`skill://<name>/<path>`) with path-traversal protection and loaded lazily via `resources/read` only when needed.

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

---

## 🚀 Quickstart & Installation

### 1. Clone & Install
```bash
git clone https://github.com/Azhy34/safe-google-ads-mcp.git
cd safe-google-ads-mcp
pip install -r requirements.txt
```

### 2. Configure Credentials (Zero-Leak)
Copy the template and provide your Google Ads developer tokens:
```bash
cp .env.example .env
```

### 3. Set your business policy
The code carries no account, coupon, host or campaign name: those are **data** in a policy file (neutral defaults ship in `config/policy.json`).
Tools that need an identity or an allowed host refuse until you set it:
```bash
cp config/policy.json config/policy.local.json    # git-ignored; edit it: accounts, URL rules, allowed hosts, ...
```
See [docs/POLICY.md](docs/POLICY.md) for every key.

### 4. Test in Official MCP Inspector
You can inspect schemas and test tools interactively without spending LLM tokens:
```bash
npx @modelcontextprotocol/inspector --web --config .mcp.json
```

### 5. Connect to Claude Code / Desktop
Add the server entry to your client configuration:
```json
{
  "mcpServers": {
    "safe-google-ads-mcp": {
      "command": "python",
      "args": ["/path/to/safe-google-ads-mcp/server.py"],
      "cwd": "/path/to/safe-google-ads-mcp"
    }
  }
}
```

### 6. Run the offline test suite (320 tests, ~3s)
```bash
python -m unittest discover -s tests
```
All **320 offline tests** run in ~3 seconds using a fictional advertiser (`tests/policy_test.json`) and never touch the network or your policy.

---

## 🏢 Business Policy: one codebase, your rules

Everything that belongs to *your* business sits in `config/policy.local.json` (or the file named by `MCP_POLICY_FILE`): your
accounts, which hosts must carry a coupon and which must not, the words that never appear in your ads, the hosts your sitelinks
and images may use, your Shopping campaign prefix, the countries you deliver to. A rule broken in a request is refused by the
shield (`REQUEST_REJECTED`) before any call to Google. See [docs/POLICY.md](docs/POLICY.md).

## 📝 Changelog
See [CHANGELOG.md](CHANGELOG.md): **1.3.0** introduces the parallel low-token audit engine (`get_campaign_audit_scorecard`, parallelized `get_ad_group_audit_brief`, compact `verify_changes_logged`) plus `rename_campaign` and `pin_rsa_headline2`/`unpin_rsa_headline2` (**68 tools**). **1.2.0** added `create_promotion_asset`, `set_campaign_dates`, `set_ad_group_audience_targeting`, and `set_shopping_product_selection` (63 tools). **1.1.0** introduced `set_ad_group_status`, `set_campaign_location`, `create_image_asset`, `create_shopping_campaign`, `check_shopping_readiness`, and the business policy layer.

---

## 📊 Live SDLC Orchestration in Jira

This framework was designed, decomposed, and built autonomously using our open-source Jira Cloud engine ([jira-cloud-automation-shield](https://github.com/Azhy34/jira-cloud-automation-shield)):

* **Public Jira Epic:** `[KAN-30] Safe Google Ads FastMCP Shield & Distributed Tracing Framework`
* **Live Kanban Board:** [Atlassian Cloud Kanban Board](https://mykhail-azhyshchev.atlassian.net/jira/software/projects/KAN/boards)
* **Automated Audit Comments:** Every task transition across `To Do` ➔ `In Progress` ➔ `Done` is stamped with correlation `trace_id`.

---

## 📄 License
MIT License. Created by [Mykhail Azhyshchev](https://azhyshchev.de).
