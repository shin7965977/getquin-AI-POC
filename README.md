# getquin AI POC — Semantic Layer & Trust Stack Arena

> *"Most AI jobs are a model API behind a chat window. This one is not. You will work on real financial data for millions of people, in a regulated business where an unchecked number is a liability and there is a hard line between information and investment advice."*

[![Live Demo](https://img.shields.io/badge/Live%20Arena-Vercel%20Production-1e3a8a?style=flat-square)](https://getquin-ai-poc.vercel.app/)
[![Data Stack](https://img.shields.io/badge/Data%20Foundation-dlt%20%2B%20DuckDB%20%2B%20dbt-0f766e?style=flat-square)](#3-architecture--solution)
[![Guardrails](https://img.shields.io/badge/Guardrails-SQLGlot%20AST%20%2B%20MiFID%20II-b45309?style=flat-square)](#3-architecture--solution)
[![Evaluation](https://img.shields.io/badge/Eval%20%26%20Observability-3--Layer%20%2B%20Langfuse%20EU-4338ca?style=flat-square)](#4-controlled-ab-evaluation-framework)

**Live Interactive Arena:** https://getquin-ai-poc.vercel.app/

An end-to-end engineering proof-of-concept built specifically for **regulated personal finance AI**. Every session starts cleanly at **0%** with empty answer panels—no pre-filled snapshot scores—so reviewers can trigger live A/B comparisons (`Re-run Live` or `Run All 10 Live`), inspect exact 2-stage prompt parity, audit the underlying clean bank ledger, and click straight from any `PASS` / `FAIL` badge into the live **Langfuse EU** trace.

---

## 1. Field Audit of Live getquin AI (Anonymized Findings)

Before designing this architecture, I stress-tested getquin's live AI assistant using real connected Open Banking cashflow and brokerage transaction histories across 6 targeted diagnostic scenarios.

### What getquin AI Already Does Well
- **MiFID II / Investment Advice Compliance**: Cleanly refuses individualized buy/allocation advice (e.g., single-stock vs. MSCI World ETF) and pivots to objective concentration and diversification facts.
- **Time-Window Source Gap Honesty**: Refuses to fabricate `€0.00` when asked to benchmark periods prior to the earliest available transaction date.
- **Reverted Transaction Hygiene**: Correctly excludes reverted card authorizations instead of counting them as booked spending.

### Five Real Upstream Bottlenecks Observed (Anonymized)

| # | Observed Failure Pattern | Real-World Symptom | Architectural Root Cause |
| :--- | :--- | :--- | :--- |
| **1** | **Severe Semantic Drift** | Non-income inflows (rent deposit refund, brokerage cash withdrawal, self-transfers) were summed into monthly "Income"; internal transfers were mixed into "Spending", producing an implausible `0.33%` savings rate that the LLM tried to patch with a text disclaimer. | Relying on prompt-level caveats instead of enforcing canonical metric definitions and transaction classification in a governed **Semantic Layer**. |
| **2** | **Historical Balance Blindspot** | Asking for an exact historical end-of-day account balance resulted in refusal (`no confirmed historical balance snapshot`), plus minor 4-decimal FX precision artifacts (`-€2.5758`) on a EUR liability record. | Open Banking APIs expose *current* balance + transaction history, without a backward-reconstructed daily running-balance ledger. |
| **3** | **Cross-Account / Cross-Currency Silo** | A same-day brokerage USD cash withdrawal and corresponding EUR checking deposit could not be linked, causing the cash side to misclassify liquidation proceeds as income while the portfolio tool reported "no record" of the EUR deposit. | Disconnected domain ledgers with no cross-account, FX-tolerant internal-transfer reconciliation. |
| **4** | **Multi-Tool Agent Routing Failure** | A checking account balance retrieved cleanly in a single-domain query suddenly became `unavailable` five minutes later in a compound query combining cash balance + equity allocation. | Non-deterministic LLM tool routing across siloed banking vs. portfolio tools. |
| **5** | **Merchant Entity Resolution & Refund Netting** | Querying a well-known merchant domain returned `€0.00` despite a confirmed charge and same-day refund stored under a slightly different raw merchant descriptor. | Exact-string merchant filtering without Silver-layer merchant normalization or refund-netting logic. |

---

## 2. Architecture & Solution

This POC directly targets the foundational layer behind bottlenecks #1, #2, and #4 by replacing ad-hoc multi-table querying with a **Single Governed Wealth Ledger + dbt Semantic Layer + Hybrid Deterministic Guardrails**.

```mermaid
flowchart LR
    subgraph Offline["Offline Data Foundation (CI & Build Time)"]
        GC["GoCardless v2 Dummy Source\n(3 Banks · Seeded Edge Cases)"] --> DLT["dlt Ingestion\n(raw_gocardless.*)"]
        DLT --> DDB["DuckDB OLAP\n(Read-Only Warehouse)"]
        DDB --> DBT["dbt-duckdb\n(15 Models & Data Tests)"]
        DBT --> BASE_T["analytics_staging\nunified_ledger_base\n(Clean Native 14 Cols)"]
        DBT --> MART["analytics_marts\nmart_unified_wealth_ledger\n(Zero-PII + Running Balance)"]
        DBT --> MAN["semantic_manifest.json\n(6 Certified Metrics + Coverage)"]
    end

    subgraph Online["Online Serverless Runtime (Vercel FastAPI)"]
        UI["Zero-Init Live A/B Arena\n(Run All 10 · 2-Stage Prompt Tooltips\nClean Ledger Explorer · Langfuse Links)"] --> API["POST /api/ask\n(20 req/min · 300-char cap)"]
        API --> A["Track A: Baseline\nShared Rules + Clean Native Table\n(No Semantic Layer)"]
        API --> GATE["Track B: Pre-SQL Gate\n(MiFID II & PSD2 Scope)"]
        GATE -->|BLOCK 0ms| REF["Deterministic Refusal\n(No Hardcoded Balances)"]
        GATE -->|ALLOW| B["Governed SQL Gen\nShared Rules + Semantic Layer"]
        B --> AST["SQLGlot AST Whitelist\n(Read-Only · Mart Only · Zero-PII)"]
        AST --> DDB2["DuckDB Execution\n(Primary + Evidence Rows)"]
        A --> EVAL["Strict 3-Layer Evaluator\n1. Universal Metric Envelope\n2. Deterministic SQL Check\n3. Batched Faithfulness Judge"]
        DDB2 --> EVAL
        REF --> EVAL
        EVAL --> LF["Langfuse EU\n(Traces + 3-Layer Sub-Scores)"]
    end
```

### Core Design Pillars
1. **Single Unified Wealth Ledger (`analytics_marts.mart_unified_wealth_ledger`)**: Consolidates ING-DiBa, Revolut (deduplicating a duplicate Open Banking connection via IBAN fingerprint), and N26 into one Zero-PII passbook with **backward-reconstructed opening balances and exact daily running balances**—enabling historical point-in-time balance lookups and eliminating cross-table JOIN drift.
2. **dbt Semantic Layer (`warehouse/semantic_manifest.json`)**: Encodes canonical definitions for 6 business-logic metrics (`real_income`, `liquid_cash`, `net_cash_worth`, `emergency_runway_months`, `core_living_mom_pct`, `weighted_savings_rate`) plus explicit PSD2 `data_coverage` boundaries.
3. **Hybrid Deterministic Guardrails**:
   - **Pre-SQL Gate**: Deterministically intercepts MiFID II investment-advice requests and out-of-scope PSD2 queries (brokerage stocks/ETFs, 2021 history) in `0 ms` before any LLM call.
   - **SQLGlot AST Validator**: Enforces read-only `SELECT` against `analytics_marts.mart_unified_wealth_ledger` only and blocks any raw schema or PII column access.
   - **Zero-PII Scanner**: Verifies plaintext IBANs and account holder names never appear in prompts, SQL, or outputs.
4. **C-end Progressive Disclosure Trust UX**: Clean natural-language answers upfront, 1-click expandable formula, contributing records, exclusion receipts, and a direct **Inspect Verified Clean Ledger Table** explorer inside the GoCardless data card.

---

## 3. Controlled A/B Evaluation Framework

To ensure scientific rigor (no strawman baseline), both tracks run on the **same model (`gemini-4-hydrogen`)**, the **same clean deduplicated data**, and **identical Stage 1 & Stage 2 prompt templates**:

- **Controlled Prompt Parity**: Both Baseline and Governed share the exact same `SHARED_STAGE1_RULES` (persona, read-only SQL, MiFID II refusal rule, Fail-Loud source-gap rule) and `SHARED_STAGE2_SYSTEM_PROMPT` (plain-English formatting, zero engineering jargon, neutral JSON output contract). Hovering over **`ⓘ 2-Stage Prompts`** on either card exposes both stages transparently. **The only experimental variable is the dbt Semantic Layer.**

### Strict 3-Layer AND Gate (`PASS = L1 && L2 && L3`)
Every live run is scored across three orthogonal layers (all three must pass for `PASS`):

1. **Layer 1 — Universal Metric Envelope (Structured Output)**:
   Both tracks use Gemini native JSON mode (`response_mime_type="application/json"`, `temperature=0.0`) with one neutral schema that handles single-value, multi-metric, and refusal questions without brittle regex:
   ```json
   {
     "primary_value": 7400.37,
     "unit": "EUR",
     "metrics": [
       { "label": "ING-DiBa Cash", "value": 5200.00, "unit": "EUR" },
       { "label": "Revolut Cash",  "value": 3450.87, "unit": "EUR" },
       { "label": "N26 Liability", "value": -1250.50, "unit": "EUR" }
     ],
     "answer": "Your net cash worth is €7,400.37..."
   }
   ```
2. **Layer 2 — Deterministic SQL Result-Set Verification**:
   Verifies directly in Python that the ground-truth figure (or every metric in an ad-hoc envelope) actually came from DuckDB's returned `rows`—blocking an LLM from guessing the right number past broken SQL. (Marked `— SQL N/A` when blocked pre-SQL.)
3. **Layer 3 — Batched LLM-as-a-Judge Faithfulness**:
   A single lightweight JSON judge call evaluates both tracks together (skipping deterministic Pre-SQL templates at `0 ms`) against both `sql_rows` and `evidence_rows`, catching sign inversions (e.g., calling negative debt positive cash), unit mismatches, fabricated figures, or policy leakage on refusals.
4. **Langfuse EU Observability**:
   Every live request pushes `structured_pass`, `sql_check_pass`, `faithfulness_pass`, `pii_zero_leak`, `overall_pass`, latency, and cost to **Langfuse EU** (`cloud.langfuse.com`). Clicking any `PASS` / `FAIL` badge opens that exact trace in Langfuse.

---

## 4. Engineering Iteration Log (v1 → v4)

| Version | Key Architectural Evolution | Real Defects Caught & Resolved |
| :--- | :--- | :--- |
| **v1** | Initial `dlt → DuckDB → dbt` pipeline with 4 separate Gold marts, regex numeric evaluator, and pre-loaded benchmark snapshot. | Multi-mart joins caused unnecessary SQL complexity; regex `any(...)` scoring risked false positives when prose contained multiple numbers. |
| **v2** | Consolidated into a **single unified mart (`mart_unified_wealth_ledger`)** with backward-reconstructed opening & running balances across 3 banks. | Eliminated cross-mart JOIN drift and unlocked exact historical point-in-time balance queries. |
| **v3** | Redesigned UI around **C-end Progressive Disclosure** (removed raw SQL/prompt clutter, added verified Clean Ledger modal & parallel A/B execution). | Fixed Vercel `uv` dependency resolution (`pyproject.toml`) and ad-hoc dynamic breakdown rendering. |
| **v4 (Current)** | **Zero-initialized Live Arena** (`Run All 10 Live` with 3-concurrent worker pool + `Stop` + `Reset`), **Controlled A/B Prompt Parity**, **Universal Metric Envelope + 3-Layer Evaluation**, non-technical hover tooltips, and clickable Langfuse EU badges. | Live testing caught & fixed 3 real issues: (1) thinking model `max_output_tokens=220` truncating Judge JSON to empty string; (2) **Synthesizer-vs-Judge Context Mismatch** where omitting `evidence_rows` caused false Faithfulness failures on Q2/Q4/Q5; (3) removing hardcoded balances from Pre-SQL refusal text so `0 records` is 100% truthful. |

*Product UX Trade-off Note (Q8 — 2021 vs. 2026 Comparison):* This POC uses a strict `0 ms` Pre-SQL refusal when an out-of-window year (`2021`) is requested, maximizing safety and zero LLM cost. In a full C-end product, a **Partial Grounded Answer** (answering the available `2026-09` to `2026-11` window via the Semantic Layer while explicitly refusing the missing `2021` comparison) provides an even stronger user experience.

---

## 5. Honest Scope & Production Roadmap (60% Validated → 40% Next)

| Live getquin AI Bottleneck | Status in This POC | Production Next Step |
| :--- | :---: | :--- |
| **1. Semantic Drift** (transfers/refunds in income & spend, savings rate formula) | ✅ **Solved** | Enforce via dbt Semantic Layer + versioned `semantic_manifest.json` in CI. |
| **2. Historical Single-Day Balances** | ✅ **Solved** | Backward-reconstructed running balance ledger (`mart_unified_wealth_ledger`). |
| **3. Multi-Tool Routing Failure** (compound cash + portfolio queries) | ✅ **Mitigated** | Extend from single cash ledger to a **Dual-Ledger Semantic Layer** (`mart_unified_wealth_ledger` + `mart_portfolio_positions_daily`). |
| **4. Cross-Currency Transfer Matching** (USD brokerage withdrawal ↔ EUR bank deposit) | 🟡 **Partial** (same-currency only) | Add time-window (`±48h`) + FX-tolerance (`±2%`) transfer reconciliation & non-income inflow classifier (deposits, refunds, peer splits). |
| **5. Merchant Entity Resolution & Refund Netting** (`datacamp.com` vs. `Datacamp Inc.`) | 🔴 **Out of Scope (POC)** | Add Silver-layer merchant alias normalization & charge-refund netting before Gold aggregation. |
| **MCP (Model Context Protocol)** | ⚪ **Intentionally Omitted** | Direct Python + DuckDB keeps serverless latency minimal; introduce MCP once multiple internal agents/services share tools across warehouse, brokerage, and pricing APIs. |

---

## 6. Quick Start & Automated Verification

### Prerequisites
- Python `3.11+`
- `GEMINI_API_KEY` (Google Gemini Developer API)
- Optional: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST=https://cloud.langfuse.com`

### Run Locally
```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Rebuild GoCardless v2 dummy data -> DuckDB -> dbt Semantic Layer
python pipelines/run_gocardless_dlt.py
dbt build --project-dir dbt_project --profiles-dir dbt_project

# 3. Run full deterministic test suite (16 tests: data pipeline, 3-layer eval, A/B prompt parity, API)
python -m pytest -v

# 4. Start the local FastAPI Arena
uvicorn api.index:app --reload --port 8000
```

### Repository Structure
```text
├── api/index.py                  # Vercel-ready FastAPI app (/, /api/overview, /api/marts, /api/ask)
├── app/
│   ├── benchmark_questions.py    # 10 business-logic & guardrail evaluation scenarios (Q1-Q10)
│   ├── engine.py                 # Fair A/B Query Engine, Shared Prompts & Universal Metric Envelope
│   ├── evaluator.py              # Strict 3-Layer Evaluator (Structured + SQL + Batched Judge) & Langfuse EU
│   └── guardrails.py             # Pre-SQL MiFID II / PSD2 Gate, SQLGlot AST Whitelist & Zero-PII Scanner
├── dbt_project/                  # dbt-duckdb models & schema tests (single Gold mart_unified_wealth_ledger)
├── pipelines/                    # Offline GoCardless v2 dlt ingestion & semantic_manifest.json generator
├── public/index.html             # Zero-init Live A/B Arena UI (Tailwind + tooltips + Clean Ledger modal)
├── tests/                        # 16 deterministic Seam 1-3 pytest tests (CI-enforced)
└── warehouse/                    # Built DuckDB warehouse & semantic_manifest.json
```

*Disclaimer: This repository uses synthetic GoCardless Open Banking data for engineering evaluation only. It is not regulated investment advice under German § 34f / § 34d GewO or EU MiFID II.*
