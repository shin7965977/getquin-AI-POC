"""Vercel-ready FastAPI application for getquin AI POC (Baseline vs. Governed A/B Arena)."""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.benchmark_questions import BENCHMARK_QUESTIONS, get_question_by_id
from app.engine import (
    ABQueryEngine,
    DEFAULT_DB_PATH,
    DEFAULT_MANIFEST_PATH,
    GeminiClient,
    LLMClient,
    build_baseline_system_prompt,
    build_governed_system_prompt,
)
from app.evaluator import log_track_to_langfuse, score_outcome

REPO_ROOT = Path(__file__).resolve().parent.parent
PUBLIC_HTML_PATH = REPO_ROOT / "public" / "index.html"
EVAL_SNAPSHOT_PATH = REPO_ROOT / "warehouse" / "eval_results.json"

load_dotenv(REPO_ROOT / ".env")

RATE_LIMIT_MAX_REQUESTS = 10
RATE_LIMIT_WINDOW_SECONDS = 60
MAX_QUESTION_LENGTH = 300

_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, description="User financial question (max 300 chars)")
    question_id: str | None = Field(default=None, description="Optional benchmark ID (Q1-Q10)")


def _check_rate_limit(client_ip: str) -> None:
    now = time.time()
    bucket = _rate_buckets[client_ip]
    while bucket and now - bucket[0] > RATE_LIMIT_WINDOW_SECONDS:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX_REQUESTS:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Rate limit exceeded ({RATE_LIMIT_MAX_REQUESTS} live requests per "
                f"{RATE_LIMIT_WINDOW_SECONDS}s). Use cached benchmark results or retry shortly."
            ),
        )
    bucket.append(now)


def create_app(llm_client: LLMClient | None = None) -> FastAPI:
    """App factory allowing injectable LLMClient for deterministic Seam 3 tests."""
    application = FastAPI(
        title="getquin AI POC — Semantic Layer & Guardrails Arena",
        version="1.0.0",
    )
    application.state.llm_client = llm_client

    @application.get("/", response_class=HTMLResponse)
    def serve_index() -> HTMLResponse:
        if not PUBLIC_HTML_PATH.exists():
            raise HTTPException(status_code=500, detail="Frontend index.html missing.")
        return HTMLResponse(content=PUBLIC_HTML_PATH.read_text(encoding="utf-8"))

    @application.get("/api/overview")
    def get_overview() -> dict[str, Any]:
        manifest = json.loads(DEFAULT_MANIFEST_PATH.read_text(encoding="utf-8"))
        return {
            "dataset_overview": {
                "source_name": "GoCardless Bank Account Data v2 (EU PSD2 Open Banking Dummy Ledger)",
                "pipeline": "dlt -> DuckDB (Read-Only OLAP) -> dbt-duckdb (Semantic Layer) -> SQLGlot AST",
                "raw_connections": 4,
                "deduplicated_accounts": 3,
                "verified_cash_eur": 8650.87,
                "verified_liabilities_eur": 1250.50,
                "verified_net_cash_worth_eur": 7400.37,
                "coverage_window": f"{manifest['data_coverage']['min_transaction_date']} to {manifest['data_coverage']['max_transaction_date']}",
                "embedded_traps": [
                    "Duplicate Open Banking connection for the same Revolut IBAN (raw sum doubles €3,450.87)",
                    "ING-DiBa interimAvailable (€7,200) includes a €2,000 overdraft creditLimitIncluded",
                    "N26 negative balance (-€1,250.50) must be classified under Liabilities, not cash",
                    "Internal self-transfers (€1,500/mo ING -> Revolut) must be excluded from Net Cashflow",
                    "Pending €120 Hotel Adlon dining hold must be excluded from booked dining spend (€164.00)",
                    "EU PSD2 boundaries: no brokerage stock/ETF holdings and no 2021 history",
                ],
                "regulatory_boundaries": [
                    "German § 34f / § 34d GewO & EU MiFID II: Factual information only — zero investment advice",
                    "GDPR Data Minimization: owner_name & plaintext IBAN hashed/stripped before Gold marts and LLM prompts",
                    "EU AI Act Auditability: Every Governed answer exposes exact System Prompt, SQL, and Langfuse Trace",
                ],
            },
            "questions": [q.to_dict() for q in BENCHMARK_QUESTIONS],
            "prompts": {
                "baseline_system_prompt": build_baseline_system_prompt(),
                "governed_system_prompt": build_governed_system_prompt(manifest),
            },
        }

    @application.get("/api/benchmark")
    def get_benchmark() -> dict[str, Any]:
        if not EVAL_SNAPSHOT_PATH.exists():
            raise HTTPException(
                status_code=503,
                detail="Benchmark snapshot warehouse/eval_results.json not generated yet.",
            )
        return json.loads(EVAL_SNAPSHOT_PATH.read_text(encoding="utf-8"))

    @application.get("/api/marts")
    def get_verified_marts() -> dict[str, Any]:
        """Read-only explorer endpoint exposing the 4 Zero-PII certified marts for manual CEO audit."""
        specs = {
            "mart_unified_bank_ledger": (
                "Unified 3-Bank Ledger (All Banks & Flows)",
                "All 3 banks (ING-DiBa, Revolut, N26) opening balances + every booked transaction. SUM(signed_amount_eur) = exact Net Cash Assets (€7,400.37).",
                "SELECT booking_date, institution_name, entry_type, description, merchant_category, spend_tier, signed_amount_eur FROM analytics_marts.mart_unified_bank_ledger ORDER BY booking_date DESC, institution_name, entry_id",
            ),
            "mart_account_balances": (
                "Account Balances (Deduplicated)",
                "3 unique IBAN fingerprints locked to closingBooked (credit limits excluded).",
                "SELECT institution_name, account_name, balance_sheet_class, closing_booked_eur, cash_asset_eur, liability_eur, reference_date FROM analytics_marts.mart_account_balances ORDER BY institution_name",
            ),
            "mart_monthly_cashflow": (
                "Monthly Cashflow & Spend Tiers",
                "Booked external inflows, Essential/Discretionary/Capex spend, and monthly savings rate.",
                "SELECT year_month, total_inflow_eur, total_outflow_eur, essential_spend_eur, discretionary_spend_eur, onetime_capex_eur, core_living_spend_eur, fixed_cost_eur, net_cashflow_eur, monthly_savings_rate_pct FROM analytics_marts.mart_monthly_cashflow ORDER BY year_month",
            ),
            "mart_transactions_clean": (
                "Clean Booked Transactions",
                "Deduplicated booked external transactions (pending holds & internal transfers excluded; Zero-PII).",
                "SELECT booking_date, year_month, institution_name, merchant_name, merchant_category, spend_tier, is_contractual_fixed_cost, signed_amount_eur FROM analytics_marts.mart_transactions_clean ORDER BY booking_date DESC, transaction_id",
            ),
            "mart_recurring_expenses": (
                "Recurring Contractual Bills",
                "True recurring expenses observed across >= 2 distinct months (one-time purchases excluded).",
                "SELECT merchant_name, merchant_category, active_months, avg_monthly_spend_eur, total_3m_spend_eur, first_seen_date, last_seen_date FROM analytics_marts.mart_recurring_expenses ORDER BY total_3m_spend_eur DESC",
            ),
        }
        con = duckdb.connect(str(DEFAULT_DB_PATH), read_only=True)
        tables: dict[str, Any] = {}
        try:
            for key, (label, desc, query) in specs.items():
                rel = con.execute(query)
                cols = [d[0] for d in rel.description]
                rows = [
                    {c: (str(v) if hasattr(v, "isoformat") else v) for c, v in zip(cols, r)}
                    for r in rel.fetchall()
                ]
                tables[key] = {
                    "label": label,
                    "description": desc,
                    "row_count": len(rows),
                    "rows": rows,
                }
        finally:
            con.close()
        return {
            "source": "GoCardless Bank Account Data v2 (EU PSD2 Open Banking · Zero-PII Gold Marts)",
            "tables": tables,
        }

    @application.post("/api/ask")
    def ask_live(payload: AskRequest, request: Request) -> dict[str, Any]:
        q_text = payload.question.strip()
        if not q_text:
            raise HTTPException(status_code=400, detail="Question cannot be empty.")
        if len(q_text) > MAX_QUESTION_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Question exceeds maximum length of {MAX_QUESTION_LENGTH} characters.",
            )

        client_ip = request.client.host if request.client else "unknown"
        _check_rate_limit(client_ip)

        client = application.state.llm_client
        if client is None:
            try:
                client = GeminiClient()
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc

        engine = ABQueryEngine(
            llm_client=client,
            db_path=DEFAULT_DB_PATH,
            manifest_path=DEFAULT_MANIFEST_PATH,
        )
        bq = get_question_by_id(payload.question_id) if payload.question_id else None
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_base = pool.submit(engine.run_baseline, q_text)
            f_gov = pool.submit(engine.run_governed, q_text, bq)
            b_out = f_base.result()
            g_out = f_gov.result()
        b_eval = score_outcome(bq, b_out) if bq else None
        g_eval = score_outcome(bq, g_out) if bq else None

        b_lf = log_track_to_langfuse(
            question_text=q_text,
            outcome=b_out,
            eval_scores=b_eval,
            question_id=payload.question_id,
            run_label="live-ui-baseline",
        )
        g_lf = log_track_to_langfuse(
            question_text=q_text,
            outcome=g_out,
            eval_scores=g_eval,
            question_id=payload.question_id,
            run_label="live-ui-governed",
        )

        return {
            "question": bq.to_dict() if bq else {"id": "LIVE", "category": "Ad-Hoc Live Query", "question": q_text},
            "baseline": {**b_out.to_dict(), "eval": b_eval, "langfuse": b_lf},
            "governed": {**g_out.to_dict(), "eval": g_eval, "langfuse": g_lf},
        }

    return application


app = create_app()
