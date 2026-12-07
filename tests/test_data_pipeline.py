"""Seam 1 Tests: Offline GoCardless dlt -> DuckDB -> Single Unified Wealth Ledger & Ground Truth."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "warehouse" / "getquin_poc.duckdb"
MANIFEST_PATH = REPO_ROOT / "warehouse" / "semantic_manifest.json"


def test_warehouse_and_single_mart_only() -> None:
    assert DB_PATH.exists(), f"Missing DuckDB warehouse at {DB_PATH}"
    assert MANIFEST_PATH.exists(), f"Missing semantic manifest at {MANIFEST_PATH}"

    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        marts = [
            r[0]
            for r in con.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'analytics_marts'"
            ).fetchall()
        ]
        assert marts == ["mart_unified_wealth_ledger"], f"Expected ONLY single unified mart, got {marts}"
    finally:
        con.close()


def test_backward_reconstructed_closing_balances_reconcile_exactly() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        balances = dict(
            con.execute(
                "SELECT institution_name, ROUND(SUM(signed_amount_eur), 2) "
                "FROM analytics_marts.mart_unified_wealth_ledger "
                "WHERE booking_status = 'booked' GROUP BY 1"
            ).fetchall()
        )
        assert balances == {
            "ING-DiBa": 5200.00,
            "N26": -1250.50,
            "Revolut": 3450.87,
        }
    finally:
        con.close()


def test_zero_pii_in_unified_ledger() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        cols = {
            r[0].lower()
            for r in con.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'analytics_marts' AND table_name = 'mart_unified_wealth_ledger'"
            ).fetchall()
        }
        forbidden_cols = {"owner_name", "iban", "remittance_information_unstructured"}
        assert cols.isdisjoint(forbidden_cols), f"PII column leaked: {cols & forbidden_cols}"
    finally:
        con.close()


def test_semantic_manifest_v3_and_all_6_ground_truths() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "3.0.0"
    assert list(manifest["certified_marts"].keys()) == ["analytics_marts.mart_unified_wealth_ledger"]
    assert len(manifest["certified_metrics"]) == 6

    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        expected = {
            "total_liquid_cash_eur": 8650.87,
            "net_cash_after_liabilities_eur": 7400.37,
            "total_3m_external_income_eur": 19600.00,
            "emergency_fund_runway_months": 4.86,
            "core_living_spend_mom_pct": 4.83,
            "overall_weighted_savings_rate_pct": 57.54,
        }
        for metric_name, expected_val in expected.items():
            actual = con.execute(manifest["certified_metrics"][metric_name]["sql"]).fetchone()[0]
            assert actual == expected_val, f"{metric_name}: expected {expected_val}, got {actual}"
    finally:
        con.close()
