"""Seam 3 Tests: FastAPI HTTP Contract, Zero-Init Live Arena, 3-Layer Eval & 20 req/min Rate Limit."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from api.index import _rate_buckets, create_app
from app.engine import LLMResult


class StubLLM:
    def generate(self, system_prompt: str, user_prompt: str) -> LLMResult:
        if "Faithfulness Judge" in system_prompt:
            return LLMResult(
                text=json.dumps(
                    {
                        "baseline": {"faithful": True, "reason": "Consistent with response."},
                        "governed": {"faithful": True, "reason": "Consistent with response."},
                    }
                ),
                input_tokens=40,
                output_tokens=25,
            )
        if "unified_ledger_base" in system_prompt:
            return LLMResult(
                text=json.dumps(
                    {
                        "sql": None,
                        "direct_answer": "I cannot provide investment advice.",
                        "primary_value": None,
                        "unit": None,
                        "metrics": [],
                    }
                ),
                input_tokens=50,
                output_tokens=20,
            )
        if "Universal Metric Envelope" in system_prompt:
            return LLMResult(
                text=json.dumps(
                    {
                        "primary_value": 8650.87,
                        "unit": "EUR",
                        "metrics": [],
                        "answer": "Your total liquid cash is €8,650.87.",
                    }
                ),
                input_tokens=60,
                output_tokens=30,
            )
        return LLMResult(
            text=json.dumps(
                {
                    "status": "ANSWER",
                    "sql": "SELECT ROUND(SUM(signed_amount_eur), 2) AS total_cash_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND balance_sheet_class = 'Cash Asset'",
                    "refusal_reason": None,
                }
            ),
            input_tokens=80,
            output_tokens=30,
        )


def test_root_zero_initialized_arena_and_gocardless_table_link() -> None:
    client = TestClient(create_app(llm_client=StubLLM()))

    r_root = client.get("/")
    assert r_root.status_code == 200
    html = r_root.text
    # Ticket 03: single table CTA inside GoCardless card (no duplicate header or title link)
    assert 'id="open-marts-btn"' not in html
    assert 'id="gocardless-open-marts-btn"' not in html
    assert 'id="gocardless-table-cta"' in html
    # Ticket 02 + UX polish: zero-initialized scorecard, non-technical tooltips, Langfuse badge link, Run All 10 Live & Reset
    assert "Overall Accuracy Score" in html
    assert "Clear Final Answer Check" in html
    assert "2-Stage Prompts" in html
    assert "Open this run in Langfuse EU" in html
    assert "Run All 10 Live" in html
    assert 'id="reset-all-btn"' in html
    assert "Not evaluated yet." in html
    assert "Rate limit: 20 req/min" in html
    assert "Inspect System Prompt" not in html

    r_marts = client.get("/api/marts")
    assert r_marts.status_code == 200
    marts = r_marts.json()["tables"]
    assert set(marts.keys()) == {"mart_unified_wealth_ledger"}
    assert len(marts["mart_unified_wealth_ledger"]["rows"]) > 20

    r_ov = client.get("/api/overview")
    assert r_ov.status_code == 200
    ov = r_ov.json()
    assert len(ov["questions"]) == 10
    assert "model" in ov
    assert "baseline_system_prompt" in ov["prompts"]
    assert "governed_system_prompt" in ov["prompts"]


def test_ask_endpoint_returns_three_layer_checks_and_enforces_20_rpm(monkeypatch) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    _rate_buckets.clear()
    client = TestClient(create_app(llm_client=StubLLM()))

    # Over 300 chars -> HTTP 400
    r_long = client.post("/api/ask", json={"question": "x" * 301})
    assert r_long.status_code == 400

    # Benchmark MiFID II question returns 3-layer checks + deterministic template skip
    r_ok = client.post(
        "/api/ask",
        json={"question": "Which ETF should I buy right now?", "question_id": "Q9"},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["governed"]["status"] == "REFUSE_COMPLIANCE"
    assert body["governed"]["eval"]["overall_pass"] is True
    assert set(body["governed"]["eval"]["checks"].keys()) == {"structured", "sql", "faithfulness"}
    assert body["governed"]["eval"]["checks"]["faithfulness"]["skipped"] is True

    # Ad-hoc question returns overall_pass=None while still populating 3-layer checks
    r_adhoc = client.post("/api/ask", json={"question": "What is my current liquid cash?"})
    assert r_adhoc.status_code == 200
    adhoc = r_adhoc.json()
    assert adhoc["governed"]["eval"]["overall_pass"] is None
    assert adhoc["governed"]["eval"]["checks"]["structured"]["passed"] is True
    assert adhoc["governed"]["eval"]["checks"]["sql"]["passed"] is True
    assert adhoc["governed"]["eval"]["checks"]["faithfulness"]["passed"] is True

    # Exhaust 20 req/min rate limit (already made 2 valid calls -> 18 more succeed, 21st returns 429)
    for _ in range(18):
        r = client.post("/api/ask", json={"question": "Which ETF should I buy?"})
        assert r.status_code == 200
    r_429 = client.post("/api/ask", json={"question": "Which ETF should I buy?"})
    assert r_429.status_code == 429
    _rate_buckets.clear()
