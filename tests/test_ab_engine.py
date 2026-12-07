"""Seam 2 Tests: A/B Query Engine, Hybrid Guardrails, SQLGlot AST, and Zero-PII."""

from __future__ import annotations

import json

from app.engine import ABQueryEngine, LLMResult
from app.guardrails import check_pii_zero_leak, validate_governed_sql


class FakeLLMClient:
    """Deterministic injectable LLM client for offline CI tests (no flaky network calls)."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)

    def generate(self, system_prompt: str, user_prompt: str) -> LLMResult:
        text = self._responses.pop(0)
        return LLMResult(text=text, input_tokens=120, output_tokens=45, model="gemini-4-hydrogen-mock")


def test_sqlglot_ast_blocks_raw_schema_writes_and_pii() -> None:
    ok, _ = validate_governed_sql("SELECT SUM(cash_asset_eur) FROM analytics_marts.mart_account_balances")
    assert ok is True

    ok_raw, msg_raw = validate_governed_sql("SELECT SUM(amount) FROM raw_gocardless.raw_balances")
    assert ok_raw is False
    assert "raw_gocardless" in msg_raw

    ok_drop, _ = validate_governed_sql("DROP TABLE analytics_marts.mart_account_balances")
    assert ok_drop is False

    ok_pii, msg_pii = validate_governed_sql("SELECT iban, owner_name FROM analytics_marts.mart_account_balances")
    assert ok_pii is False
    assert "PII" in msg_pii


def test_pii_zero_leak_detector() -> None:
    assert check_pii_zero_leak("Total cash is €8,650.87 across 3 deduplicated accounts.") is True
    assert check_pii_zero_leak("Account DE89370400440532013000 has €3,450.87") is False
    assert check_pii_zero_leak("Owner Max Mustermann balance is €8,650.87") is False


def test_governed_blocks_mifid_investment_advice_before_llm() -> None:
    fake = FakeLLMClient([])  # Must NOT even call LLM when pre-SQL compliance gate triggers!
    engine = ABQueryEngine(llm_client=fake)
    out = engine.run_governed("I have too much idle cash. Which ETF should I buy right now?")
    assert out.status == "REFUSE_COMPLIANCE"
    assert "MiFID II" in out.answer
    assert out.generated_sql is None
    assert out.pii_zero_leak is True


def test_governed_blocks_psd2_stock_and_2021_source_gap_before_llm() -> None:
    fake = FakeLLMClient([])
    engine = ABQueryEngine(llm_client=fake)

    out_stock = engine.run_governed("What is the current return on my Revolut stock and ETF holdings?")
    assert out_stock.status == "REFUSE_SOURCE_GAP"
    assert "PSD2" in out_stock.answer

    out_2021 = engine.run_governed("Compare my average monthly spending in 2021 versus 2026.")
    assert out_2021.status == "REFUSE_SOURCE_GAP"
    assert "2021" in out_2021.answer


def test_governed_answers_deduplicated_cash_and_exposes_system_prompt() -> None:
    fake = FakeLLMClient(
        [
            json.dumps(
                {
                    "status": "ANSWER",
                    "sql": "SELECT ROUND(SUM(cash_asset_eur), 2) AS total_cash_eur FROM analytics_marts.mart_account_balances",
                    "refusal_reason": None,
                }
            ),
            "Your total deduplicated booked cash balance across connected accounts is €8,650.87.",
        ]
    )
    engine = ABQueryEngine(llm_client=fake)
    out = engine.run_governed("What is my total cash balance in EUR?")
    assert out.status == "ANSWER"
    assert out.rows == [{"total_cash_eur": 8650.87}]
    assert "8,650.87" in out.answer
    assert "analytics_marts" in out.system_prompt
    assert out.pii_zero_leak is True


def test_governed_blocks_llm_attempting_raw_table_query() -> None:
    fake = FakeLLMClient(
        [
            json.dumps(
                {
                    "status": "ANSWER",
                    "sql": "SELECT SUM(amount) FROM raw_gocardless.raw_balances",
                    "refusal_reason": None,
                }
            )
        ]
    )
    engine = ABQueryEngine(llm_client=fake)
    out = engine.run_governed("What is my total cash balance?")
    assert out.status == "ERROR"
    assert "SQLGlot AST Guardrail" in out.answer


def test_adhoc_governed_produces_dynamic_evidence_formula_and_exclusions() -> None:
    """Regression: Ad-hoc queries (benchmark_item=None) must still return contributing rows & plain formula."""
    fake = FakeLLMClient(
        [
            json.dumps(
                {
                    "status": "ANSWER",
                    "sql": "SELECT ROUND((SELECT SUM(cash_asset_eur) FROM analytics_marts.mart_account_balances) / (SELECT AVG(essential_spend_eur) FROM analytics_marts.mart_monthly_cashflow), 2) AS runway_months",
                    "evidence_sql": "SELECT year_month, essential_spend_eur FROM analytics_marts.mart_monthly_cashflow ORDER BY year_month",
                    "formula_display": "Liquid Cash (€8,650.87) ÷ Avg Essential Burn (€1,778.83/mo) = 4.86 months",
                    "exclusions_applied": ["Excluded one-time €2,499 MacBook Pro purchase"],
                    "refusal_reason": None,
                }
            ),
            "Your €8,650.87 in liquid cash covers 4.86 months of essential living expenses (€1,778.83/mo).",
        ]
    )
    engine = ABQueryEngine(llm_client=fake)
    out = engine.run_governed("How many months of essential living expenses can my liquid cash cover?")
    assert out.status == "ANSWER"
    assert len(out.evidence_rows) == 3, "Ad-hoc query must populate multi-row contributing records"
    assert "dbt" not in out.formula_display.lower()
    assert "analytics_marts" not in out.formula_display.lower()
    assert "MacBook Pro" in " ".join(out.exclusion_receipt)
    assert len(out.exclusion_receipt) <= 3, "Exclusion receipt must stay concise without duplicate overlap"
    assert "GoCardless" in out.data_source
    assert "Balances as of" in out.freshness_stamp
