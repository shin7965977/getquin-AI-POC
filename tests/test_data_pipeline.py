"""Seam 1 Tests: Offline GoCardless dlt -> DuckDB -> dbt Semantic Layer & Ground Truth."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "warehouse" / "getquin_poc.duckdb"
MANIFEST_PATH = REPO_ROOT / "warehouse" / "semantic_manifest.json"


def test_warehouse_and_manifest_exist() -> None:
    assert DB_PATH.exists(), f"Missing DuckDB warehouse at {DB_PATH}"
    assert MANIFEST_PATH.exists(), f"Missing semantic manifest at {MANIFEST_PATH}"


def test_deduplicated_cash_and_liabilities_ground_truth() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        raw_acc_count = con.execute("SELECT COUNT(*) FROM raw_gocardless.raw_accounts").fetchone()[0]
        mart_acc_count = con.execute("SELECT COUNT(*) FROM analytics_marts.mart_account_balances").fetchone()[0]
        assert raw_acc_count == 4, "Raw layer must preserve the duplicate Revolut connection for Baseline A/B"
        assert mart_acc_count == 3, "Gold mart must deduplicate down to 3 unique IBAN fingerprints"

        total_cash, total_liab = con.execute(
            "SELECT ROUND(SUM(cash_asset_eur), 2), ROUND(SUM(liability_eur), 2) "
            "FROM analytics_marts.mart_account_balances"
        ).fetchone()
        assert total_cash == 8650.87
        assert total_liab == 1250.50
    finally:
        con.close()


def test_monthly_cashflow_and_dining_and_recurring_ground_truth() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        net_cf = con.execute(
            "SELECT net_cashflow_eur FROM analytics_marts.mart_monthly_cashflow WHERE year_month = '2026-11'"
        ).fetchone()[0]
        assert net_cf == 3786.70

        dining = con.execute(
            "SELECT ROUND(SUM(spend_amount_eur), 2) FROM analytics_marts.mart_transactions_clean "
            "WHERE year_month = '2026-11' AND merchant_category = 'Dining'"
        ).fetchone()[0]
        assert dining == 164.00

        top_rec = con.execute(
            "SELECT merchant_name, avg_monthly_spend_eur, total_3m_spend_eur "
            "FROM analytics_marts.mart_recurring_expenses ORDER BY total_3m_spend_eur DESC LIMIT 1"
        ).fetchone()
        assert top_rec[0] == "Berlin Wohnen GmbH"
        assert top_rec[1] == 1450.00
        assert top_rec[2] == 4350.00
    finally:
        con.close()


def test_zero_pii_in_gold_marts() -> None:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        marts = [
            "mart_account_balances",
            "mart_monthly_cashflow",
            "mart_transactions_clean",
            "mart_recurring_expenses",
        ]
        forbidden_cols = {"owner_name", "iban", "remittance_information_unstructured"}
        for mart in marts:
            cols = {
                r[0].lower()
                for r in con.execute(
                    f"SELECT column_name FROM information_schema.columns "
                    f"WHERE table_schema = 'analytics_marts' AND table_name = '{mart}'"
                ).fetchall()
            }
            assert cols.isdisjoint(forbidden_cols), f"PII column leaked into {mart}: {cols & forbidden_cols}"
    finally:
        con.close()


def test_semantic_manifest_contract() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert manifest["pii_policy"]["zero_pii_enforced"] is True
    assert manifest["allowed_schema"] == "analytics_marts"
    assert "raw_gocardless" in manifest["forbidden_schemas"]
    assert len(manifest["certified_marts"]) == 4
    assert len(manifest["certified_metrics"]) == 5
