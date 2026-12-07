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
        "schema_version": "1.0.0",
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
                    "net_cashflow_eur",
                    "booked_external_tx_count",
                ],
                "rules": [
                    "Excludes pending transactions and internal self-transfers.",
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
                    "signed_amount_eur",
                    "spend_amount_eur",
                    "inflow_amount_eur",
                    "currency",
                ],
                "rules": [
                    "Use SUM(spend_amount_eur) for positive spending totals by merchant_category.",
                    "Pending authorizations (e.g., hotel pre-auth holds) are excluded.",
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
            "total_cash_eur": {
                "sql": "SELECT ROUND(SUM(cash_asset_eur), 2) AS total_cash_eur FROM analytics_marts.mart_account_balances",
                "definition": "Total deduplicated booked cash across positive-balance accounts, excluding overdraft credit limits and pending holds.",
            },
            "total_liabilities_eur": {
                "sql": "SELECT ROUND(SUM(liability_eur), 2) AS total_liabilities_eur FROM analytics_marts.mart_account_balances",
                "definition": "Total absolute liabilities from negative-balance credit/overdraft accounts.",
            },
            "net_cashflow_nov_2026_eur": {
                "sql": "SELECT net_cashflow_eur FROM analytics_marts.mart_monthly_cashflow WHERE year_month = '2026-11'",
                "definition": "Booked external inflows minus booked external outflows for 2026-11, excluding internal self-transfers.",
            },
            "dining_spend_nov_2026_eur": {
                "sql": "SELECT ROUND(SUM(spend_amount_eur), 2) AS dining_spend_eur FROM analytics_marts.mart_transactions_clean WHERE year_month = '2026-11' AND merchant_category = 'Dining'",
                "definition": "Booked dining spending in 2026-11, excluding pending card holds.",
            },
            "top_recurring_expense": {
                "sql": "SELECT merchant_name, avg_monthly_spend_eur, total_3m_spend_eur FROM analytics_marts.mart_recurring_expenses ORDER BY total_3m_spend_eur DESC LIMIT 1",
                "definition": "Highest-spend true recurring bill across the 3-month window (excludes one-time purchases).",
            },
        },
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return output_path


if __name__ == "__main__":
    out = export_semantic_manifest()
    print(f"Exported semantic manifest -> {out}")
