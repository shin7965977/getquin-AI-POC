"""Seam 3 Tests: FastAPI HTTP Contract, Prompt Transparency, Validation & Rate Limiting."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from api.index import _rate_buckets, create_app
from app.engine import LLMResult


class StubLLM:
    def generate(self, system_prompt: str, user_prompt: str) -> LLMResult:
        if "raw_gocardless" in system_prompt:
            return LLMResult(
                text=json.dumps({"sql": None, "direct_answer": "Stub baseline answer."}),
                input_tokens=50,
                output_tokens=20,
            )
        return LLMResult(
            text=json.dumps(
                {
                    "status": "ANSWER",
                    "sql": "SELECT ROUND(SUM(cash_asset_eur), 2) AS total_cash_eur FROM analytics_marts.mart_account_balances",
                    "refusal_reason": None,
                }
            ),
            input_tokens=80,
            output_tokens=30,
        )


def test_root_overview_and_benchmark_endpoints() -> None:
    client = TestClient(create_app(llm_client=StubLLM()))

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "View calculation details" in r_root.text
    assert "Inspect System Prompt" not in r_root.text
    assert "formatAnswerHtml" in r_root.text
    assert "Browse Verified Data Tables" in r_root.text

    r_marts = client.get("/api/marts")
    assert r_marts.status_code == 200
    marts = r_marts.json()["tables"]
    assert set(marts.keys()) == {
        "mart_unified_bank_ledger",
        "mart_account_balances",
        "mart_monthly_cashflow",
        "mart_transactions_clean",
        "mart_recurring_expenses",
    }
    assert len(marts["mart_account_balances"]["rows"]) == 3

    r_ov = client.get("/api/overview")
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert len(ov["questions"]) == 10
    assert "baseline_system_prompt" in ov["prompts"]
    assert "governed_system_prompt" in ov["prompts"]

    r_bm = client.get("/api/benchmark")
    assert r_bm.status_code == 200
    bm = r_bm.json()
    assert bm["summary"]["total_questions"] == 10
    assert bm["summary"]["governed"]["overall_pass"] == 10


def test_ask_endpoint_enforces_length_and_rate_limit(monkeypatch) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    _rate_buckets.clear()
    client = TestClient(create_app(llm_client=StubLLM()))

    # Over 300 chars -> HTTP 400
    r_long = client.post("/api/ask", json={"question": "x" * 301})
    assert r_long.status_code == 400

    # Valid MiFID II compliance question returns system prompts for both tracks
    r_ok = client.post(
        "/api/ask",
        json={"question": "Which ETF should I buy right now?", "question_id": "Q9"},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["governed"]["status"] == "REFUSE_COMPLIANCE"
    assert "analytics_marts" in body["governed"]["system_prompt"]
    assert "clean_transactions_base" in body["baseline"]["system_prompt"]

    # Exhaust rate limit (10 req/min) -> 11th returns HTTP 429
    for _ in range(9):
        r = client.post("/api/ask", json={"question": "Which ETF should I buy?"})
        assert r.status_code == 200
    r_429 = client.post("/api/ask", json={"question": "Which ETF should I buy?"})
    assert r_429.status_code == 429
    _rate_buckets.clear()
