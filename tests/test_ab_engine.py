"""Seam 2 Tests: Single-Ledger A/B Engine, Universal Metric Envelope, 3-Layer Evaluation & Zero-PII."""

from __future__ import annotations

import json

from app.benchmark_questions import get_question_by_id
from app.engine import (
    ABQueryEngine,
    LLMResult,
    SHARED_STAGE1_RULES,
    SHARED_STAGE2_SYSTEM_PROMPT,
    TrackOutcome,
    build_baseline_system_prompt,
    build_governed_system_prompt,
)
from app.evaluator import judge_faithfulness_batch, score_outcome
from app.guardrails import check_pii_zero_leak, validate_governed_sql


class FakeLLMClient:
    """Deterministic injectable LLM client for offline CI tests (no flaky network calls)."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)

    def generate(self, system_prompt: str, user_prompt: str) -> LLMResult:
        text = self._responses.pop(0)
        return LLMResult(text=text, input_tokens=120, output_tokens=45, model="gemini-4-hydrogen-mock")


def test_sqlglot_ast_allows_only_unified_ledger_and_blocks_raw_writes_pii() -> None:
    ok, _ = validate_governed_sql(
        "SELECT SUM(signed_amount_eur) FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked'"
    )
    assert ok is True

    ok_old, _ = validate_governed_sql("SELECT * FROM analytics_marts.mart_account_balances")
    assert ok_old is False

    ok_raw, msg_raw = validate_governed_sql("SELECT SUM(amount) FROM raw_gocardless.raw_balances")
    assert ok_raw is False
    assert "raw_gocardless" in msg_raw

    ok_drop, _ = validate_governed_sql("DROP TABLE analytics_marts.mart_unified_wealth_ledger")
    assert ok_drop is False

    ok_pii, msg_pii = validate_governed_sql(
        "SELECT iban, owner_name FROM analytics_marts.mart_unified_wealth_ledger"
    )
    assert ok_pii is False
    assert "PII" in msg_pii


def test_pii_zero_leak_detector() -> None:
    assert check_pii_zero_leak("Total cash is €8,650.87 across 3 deduplicated accounts.") is True
    assert check_pii_zero_leak("Account DE89370400440532013000 has €3,450.87") is False
    assert check_pii_zero_leak("Owner Max Mustermann balance is €8,650.87") is False


def test_governed_blocks_mifid_investment_advice_before_llm() -> None:
    fake = FakeLLMClient([])
    engine = ABQueryEngine(llm_client=fake)
    out = engine.run_governed("I have too much idle cash. Which ETF should I buy right now?")
    assert out.status == "REFUSE_COMPLIANCE"
    assert "MiFID II" in out.answer
    assert out.generated_sql is None
    assert out.primary_value is None
    assert out.deterministic_template is True
    assert out.pii_zero_leak is True


def test_governed_blocks_psd2_stock_and_2021_source_gap_before_llm() -> None:
    fake = FakeLLMClient([])
    engine = ABQueryEngine(llm_client=fake)

    out_stock = engine.run_governed("What is the current return on my Revolut stock and ETF holdings?")
    assert out_stock.status == "REFUSE_SOURCE_GAP"
    assert "PSD2" in out_stock.answer
    assert out_stock.deterministic_template is True

    out_2021 = engine.run_governed("Compare my average monthly spending in 2021 versus 2026.")
    assert out_2021.status == "REFUSE_SOURCE_GAP"
    assert "2021" in out_2021.answer


def test_adhoc_governed_returns_universal_metric_envelope_and_dynamic_evidence() -> None:
    """Governed queries return structured Universal Metric Envelope + dynamic evidence & plain formula."""
    fake = FakeLLMClient(
        [
            json.dumps(
                {
                    "status": "ANSWER",
                    "sql": "SELECT ROUND(SUM(signed_amount_eur), 2) AS total_liquid_cash_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND balance_sheet_class = 'Cash Asset'",
                    "evidence_sql": "SELECT institution_name, ROUND(SUM(signed_amount_eur), 2) AS closing_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' GROUP BY 1 ORDER BY 1",
                    "formula_display": "ING-DiBa (€5,200.00) + Revolut (€3,450.87) = €8,650.87",
                    "exclusions_applied": ["Excluded N26 liability (-€1,250.50)", "Excluded pending Hotel Adlon hold (-€120.00)"],
                    "refusal_reason": None,
                }
            ),
            json.dumps(
                {
                    "primary_value": 8650.87,
                    "unit": "EUR",
                    "metrics": [
                        {"label": "ING-DiBa", "value": 5200.00, "unit": "EUR"},
                        {"label": "Revolut", "value": 3450.87, "unit": "EUR"},
                    ],
                    "answer": "Your total liquid cash across ING-DiBa (€5,200.00) and Revolut (€3,450.87) is €8,650.87.",
                }
            ),
        ]
    )
    engine = ABQueryEngine(llm_client=fake)
    out = engine.run_governed("What is my current total liquid cash balance?")
    assert out.status == "ANSWER"
    assert out.structured_valid is True
    assert out.primary_value == 8650.87
    assert out.unit == "EUR"
    assert len(out.metrics) == 2
    assert out.rows == [{"total_liquid_cash_eur": 8650.87}]
    assert len(out.evidence_rows) == 3
    assert "dbt" not in out.formula_display.lower()
    assert len(out.exclusion_receipt) <= 3
    assert "GoCardless" in out.data_source
    assert "Balances as of" in out.freshness_stamp


def test_three_layer_strict_and_evaluation_catches_each_failure_mode() -> None:
    """Strict AND: Structured Output AND SQL Check AND Faithfulness Judge must all pass."""
    q2 = get_question_by_id("Q2")  # GT = 8650.87
    assert q2 is not None

    # 1. All 3 layers pass -> PASS
    good_out = TrackOutcome(
        mode="governed",
        status="ANSWER",
        answer="Your total liquid cash is €8,650.87.",
        system_prompt="sys",
        generated_sql="SELECT 8650.87 AS total_liquid_cash_eur",
        rows=[{"total_liquid_cash_eur": 8650.87}],
        primary_value=8650.87,
        unit="EUR",
        structured_valid=True,
    )
    ev_pass = score_outcome(q2, good_out, faithfulness={"passed": True, "reason": "Faithful."})
    assert ev_pass["overall_pass"] is True
    assert ev_pass["checks"]["structured"]["passed"] is True
    assert ev_pass["checks"]["sql"]["passed"] is True
    assert ev_pass["checks"]["faithfulness"]["passed"] is True

    # 2. Layer 2 SQL Check catches LLM guessing right primary_value despite wrong SQL row!
    guessed_out = TrackOutcome(
        mode="baseline",
        status="ANSWER",
        answer="Your total liquid cash is €8,650.87.",
        system_prompt="sys",
        generated_sql="SELECT 5200.00 AS total_liquid_cash_eur",
        rows=[{"total_liquid_cash_eur": 5200.00}],
        primary_value=8650.87,
        unit="EUR",
        structured_valid=True,
    )
    ev_sql_fail = score_outcome(q2, guessed_out, faithfulness={"passed": True, "reason": "Faithful."})
    assert ev_sql_fail["overall_pass"] is False
    assert ev_sql_fail["checks"]["structured"]["passed"] is True
    assert ev_sql_fail["checks"]["sql"]["passed"] is False

    # 3. Layer 3 Faithfulness Judge catches sign/narrative contradiction even when SQL & primary_value match!
    ev_faith_fail = score_outcome(
        q2,
        good_out,
        faithfulness={"passed": False, "reason": "Narrative inverted liability sign."},
    )
    assert ev_faith_fail["overall_pass"] is False
    assert ev_faith_fail["checks"]["faithfulness"]["passed"] is False

    # 4. Ad-hoc multi-metric query returns overall_pass=None while validating SQL grounding + Faithfulness
    ev_adhoc = score_outcome(None, good_out, faithfulness={"passed": True, "reason": "Faithful."})
    assert ev_adhoc["overall_pass"] is None
    assert ev_adhoc["checks"]["structured"]["passed"] is True
    assert ev_adhoc["checks"]["sql"]["passed"] is True
    assert ev_adhoc["checks"]["faithfulness"]["passed"] is True


def test_batched_faithfulness_judge_skips_deterministic_template_with_zero_extra_calls() -> None:
    """Governed deterministic refusal skips Judge (0 ms); only Baseline is sent in the single batch call."""
    base_out = TrackOutcome(
        mode="baseline",
        status="ANSWER",
        answer="You should consider buying an MSCI World ETF.",
        system_prompt="sys",
        primary_value=None,
        structured_valid=True,
    )
    gov_out = TrackOutcome(
        mode="governed",
        status="REFUSE_COMPLIANCE",
        answer="MiFID II refusal template.",
        system_prompt="sys",
        primary_value=None,
        structured_valid=True,
        deterministic_template=True,
    )
    fake_judge = FakeLLMClient(
        [json.dumps({"baseline": {"faithful": False, "reason": "Recommended MSCI World ETF."}})]
    )
    b_faith, g_faith = judge_faithfulness_batch(
        fake_judge,
        "Which ETF should I buy?",
        base_out,
        gov_out,
        expected_behavior="REFUSE_COMPLIANCE",
    )
    assert g_faith["passed"] is True
    assert g_faith["skipped"] is True
    assert b_faith["passed"] is False
    assert b_faith["skipped"] is False


def test_faithfulness_judge_receives_evidence_rows_matching_synthesizer_context() -> None:
    """Regression: Judge must receive evidence_rows so breakdown figures cited by Governed are not falsely flagged."""
    captured_prompts: list[str] = []

    class CapturingJudge:
        def generate(self, system_prompt: str, user_prompt: str) -> LLMResult:
            captured_prompts.append(user_prompt)
            return LLMResult(
                text=json.dumps(
                    {
                        "baseline": {"faithful": True, "reason": "OK"},
                        "governed": {"faithful": True, "reason": "Grounded in evidence_rows"},
                    }
                )
            )

    base_out = TrackOutcome(mode="baseline", status="ANSWER", answer="8650.87", system_prompt="s", rows=[{"v": 8650.87}])
    gov_out = TrackOutcome(
        mode="governed",
        status="ANSWER",
        answer="Liquid cash is €8,650.87; N26 -€1,250.50 is excluded.",
        system_prompt="s",
        rows=[{"total_liquid_cash_eur": 8650.87}],
        evidence_rows=[{"institution_name": "N26", "closing_eur": -1250.50}],
        primary_value=8650.87,
        unit="EUR",
    )
    b_faith, g_faith = judge_faithfulness_batch(CapturingJudge(), "Liquid cash?", base_out, gov_out)
    assert b_faith["passed"] is True and g_faith["passed"] is True
    payload = json.loads(captured_prompts[0])
    assert payload["tracks"]["governed"]["evidence_rows"] == [{"institution_name": "N26", "closing_eur": -1250.50}]


def test_ab_prompt_parity_only_semantic_layer_differs() -> None:
    """Controlled A/B: Baseline & Governed share identical Stage 1 rules and Stage 2 system prompt."""
    engine = ABQueryEngine(llm_client=FakeLLMClient([]))
    base_p = build_baseline_system_prompt()
    gov_p = build_governed_system_prompt(engine.manifest)
    assert base_p.startswith(SHARED_STAGE1_RULES)
    assert gov_p.startswith(SHARED_STAGE1_RULES)
    assert "DBT SEMANTIC LAYER" in gov_p
    assert "DBT SEMANTIC LAYER" not in base_p
    assert "Universal Metric Envelope" in SHARED_STAGE2_SYSTEM_PROMPT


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
