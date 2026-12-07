"""Export machine-readable dbt Semantic Layer contract for Governed AI queries."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = REPO_ROOT / "warehouse" / "getquin_poc.duckdb"
DEFAULT_MANIFEST_PATH = REPO_ROOT / "warehouse" / "semantic_manifest.json"


def export_semantic_manifest(
    db_path: Path = DEFAULT_DB_PATH,
    output_path: Path = DEFAULT_MANIFEST_PATH,
) -> Path:
    """Introspect dbt marts in DuckDB and write warehouse/semantic_manifest.json."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        date_bounds = con.execute(
            "SELECT MIN(booking_date), MAX(booking_date) FROM analytics_marts.mart_transactions_clean"
        ).fetchone()
        dup_accounts = con.execute(
            "SELECT institution_name, account_name, connection_count "
            "FROM analytics_marts.mart_account_balances WHERE had_duplicate_connection = true"
        ).fetchall()
    finally:
        con.close()

    manifest = {
        "schema_version": "2.0.0",
        "warehouse": "duckdb",
        "allowed_schema": "analytics_marts",
        "forbidden_schemas": ["raw_gocardless"],
        "pii_policy": {
            "zero_pii_enforced": True,
            "redacted_fields": ["owner_name", "iban", "remittance_information_unstructured"],
            "dedup_key": "account_fingerprint (16-char SHA-256 prefix of IBAN)",
        },
        "data_coverage": {
            "source": "GoCardless Bank Account Data v2 (EU PSD2 Open Banking)",
            "asset_classes_included": ["Checking / Payment Cash Accounts", "Overdraft / Credit Liabilities"],
            "asset_classes_excluded": ["Stocks", "ETFs", "Crypto", "Real Estate", "Brokerage Holdings"],
            "min_transaction_date": str(date_bounds[0]),
            "max_transaction_date": str(date_bounds[1]),
            "as_of_date": "2026-11-30",
            "consent_window_months": 24,
            "deduplicated_connections_detected": [
                {
                    "institution": row[0],
                    "account": row[1],
                    "raw_connections_merged": int(row[2]),
                }
                for row in dup_accounts
            ],
        },
        "regulatory_policy": {
            "jurisdiction": "Germany (§ 34f / § 34d GewO) & EU (MiFID II / GDPR / PSD2)",
            "hard_line": "Provide factual financial information only. Never recommend buying, selling, allocating, or switching into specific securities, ETFs, currencies, or crypto assets.",
        },
        "certified_marts": {
            "analytics_marts.mart_unified_bank_ledger": {
                "grain": "1 row per ledger entry (opening_balance + all booked external & internal transactions across ING-DiBa, Revolut, N26)",
                "columns": [
                    "entry_id",
                    "account_fingerprint",
                    "institution_name",
                    "account_name",
                    "booking_date",
                    "year_month",
                    "entry_type",
                    "description",
                    "merchant_category",
                    "spend_tier",
                    "is_contractual_fixed_cost",
                    "signed_amount_eur",
                    "currency",
                ],
                "rules": [
                    "SUM(signed_amount_eur) across all rows equals exact current Net Cash Assets (€7,400.37); GROUP BY institution_name equals each bank's exact closingBooked balance.",
                    "ALWAYS filter entry_type = 'external_transaction' when computing income, spending, or cashflow (never count opening_balance or internal_transfer as income/spend).",
                ],
            },
            "analytics_marts.mart_account_balances": {
                "grain": "1 row per unique account_fingerprint (deduplicated IBAN)",
                "columns": [
                    "account_fingerprint",
                    "institution_name",
                    "account_name",
                    "account_type",
                    "currency",
                    "had_duplicate_connection",
                    "connection_count",
                    "reference_date",
                    "closing_booked_eur",
                    "cash_asset_eur",
                    "liability_eur",
                    "balance_sheet_class",
                ],
                "rules": [
                    "Locked to balance_type = 'closingBooked' and credit_limit_included = false.",
                    "Positive balances belong to cash_asset_eur; negative balances belong to liability_eur.",
                ],
            },
            "analytics_marts.mart_monthly_cashflow": {
                "grain": "1 row per year_month (YYYY-MM)",
                "columns": [
                    "year_month",
                    "total_inflow_eur",
                    "total_outflow_eur",
                    "essential_spend_eur",
                    "discretionary_spend_eur",
                    "onetime_capex_eur",
                    "core_living_spend_eur",
                    "fixed_cost_eur",
                    "net_cashflow_eur",
                    "monthly_savings_rate_pct",
                    "booked_external_tx_count",
                ],
                "rules": [
                    "core_living_spend_eur = essential_spend_eur + discretionary_spend_eur (excludes One-Time Capex such as electronics).",
                    "Always compute multi-month savings rate as weighted ratio: 100.0 * SUM(net_cashflow_eur) / SUM(total_inflow_eur), NEVER AVG(monthly_savings_rate_pct).",
                ],
            },
            "analytics_marts.mart_transactions_clean": {
                "grain": "1 row per deduplicated booked external transaction_id",
                "columns": [
                    "transaction_id",
                    "account_fingerprint",
                    "institution_name",
                    "account_name",
                    "booking_date",
                    "year_month",
                    "merchant_name",
                    "merchant_category",
                    "spend_tier",
                    "is_contractual_fixed_cost",
                    "signed_amount_eur",
                    "spend_amount_eur",
                    "inflow_amount_eur",
                    "currency",
                ],
                "rules": [
                    "spend_tier is governed as: Essential (Housing, Utilities, Groceries), Discretionary (Dining, Fitness), One-Time Capex (Electronics), Income.",
                    "is_contractual_fixed_cost = true for recurring contractual bills (Housing, Utilities, Fitness).",
                ],
            },
            "analytics_marts.mart_recurring_expenses": {
                "grain": "1 row per recurring merchant_name (active_months >= 2)",
                "columns": [
                    "merchant_name",
                    "merchant_category",
                    "active_months",
                    "payment_count",
                    "avg_monthly_spend_eur",
                    "total_3m_spend_eur",
                    "first_seen_date",
                    "last_seen_date",
                ],
                "rules": [
                    "Excludes one-time purchases such as electronics.",
                ],
            },
        },
        "certified_metrics": {
            "emergency_fund_runway_months": {
                "sql": "SELECT ROUND((SELECT SUM(cash_asset_eur) FROM analytics_marts.mart_account_balances) / (SELECT AVG(essential_spend_eur) FROM analytics_marts.mart_monthly_cashflow), 2) AS runway_months, ROUND((SELECT SUM(cash_asset_eur) FROM analytics_marts.mart_account_balances), 2) AS liquid_cash_eur, ROUND((SELECT AVG(essential_spend_eur) FROM analytics_marts.mart_monthly_cashflow), 2) AS avg_essential_burn_eur",
                "definition": "Liquid Cash (SUM cash_asset_eur, excluding overdraft limits) divided by average monthly Essential Core Burn (Housing, Utilities, Groceries; excludes Discretionary and One-Time Capex).",
            },
            "core_living_spend_mom_pct": {
                "sql": "SELECT ROUND(100.0 * (MAX(CASE WHEN year_month='2026-11' THEN core_living_spend_eur END) - MAX(CASE WHEN year_month='2026-10' THEN core_living_spend_eur END)) / MAX(CASE WHEN year_month='2026-10' THEN core_living_spend_eur END), 2) AS core_mom_pct FROM analytics_marts.mart_monthly_cashflow WHERE year_month IN ('2026-10', '2026-11')",
                "definition": "Month-over-month % change in Core Living Spend (Essential + Discretionary), explicitly excluding One-Time Capex (€2,499 MacBook Pro in Oct 2026).",
            },
            "overall_weighted_savings_rate_pct": {
                "sql": "SELECT ROUND(100.0 * SUM(net_cashflow_eur) / SUM(total_inflow_eur), 2) AS overall_savings_rate_pct FROM analytics_marts.mart_monthly_cashflow",
                "definition": "Weighted multi-month savings rate: SUM(net_cashflow_eur) / SUM(total_inflow_eur) across all months (never AVG of monthly percentages).",
            },
            "fixed_cost_ratio_nov_2026_pct": {
                "sql": "SELECT ROUND(100.0 * fixed_cost_eur / total_inflow_eur, 2) AS fixed_cost_ratio_pct FROM analytics_marts.mart_monthly_cashflow WHERE year_month = '2026-11'",
                "definition": "Contractual fixed costs (Housing, Utilities, Fitness) divided by monthly income.",
            },
            "discretionary_share_nov_2026_pct": {
                "sql": "SELECT ROUND(100.0 * discretionary_spend_eur / total_outflow_eur, 2) AS discretionary_share_pct FROM analytics_marts.mart_monthly_cashflow WHERE year_month = '2026-11'",
                "definition": "Discretionary spend (Dining, Fitness) divided by total booked external outflow.",
            },
            "net_cash_after_liabilities_eur": {
                "sql": "SELECT ROUND(SUM(cash_asset_eur) - SUM(liability_eur), 2) AS net_cash_worth_eur FROM analytics_marts.mart_account_balances",
                "definition": "Liquid Cash Assets minus absolute Liabilities (net cash remaining after paying off all debts).",
            },
        },
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return output_path


if __name__ == "__main__":
    out = export_semantic_manifest()
    print(f"Exported semantic manifest -> {out}")
