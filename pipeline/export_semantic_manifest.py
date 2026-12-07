"""Export v3.0 machine-readable dbt Semantic Layer contract for Single Unified Wealth Ledger."""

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
    """Introspect analytics_marts.mart_unified_wealth_ledger and write semantic_manifest.json."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        date_bounds = con.execute(
            "SELECT MIN(booking_date), MAX(booking_date) "
            "FROM analytics_marts.mart_unified_wealth_ledger "
            "WHERE entry_type = 'external_transaction' AND booking_status = 'booked'"
        ).fetchone()
    finally:
        con.close()

    manifest = {
        "schema_version": "3.0.0",
        "warehouse": "duckdb",
        "allowed_schema": "analytics_marts",
        "forbidden_schemas": ["raw_gocardless"],
        "pii_policy": {
            "zero_pii_enforced": True,
            "redacted_fields": ["owner_name", "iban", "remittance_information_unstructured"],
            "dedup_key": "account_fingerprint (16-char SHA-256 prefix of IBAN)",
        },
        "data_coverage": {
            "source": "GoCardless Bank Account Data v2 (EU PSD2 Open Banking · 3 Banks: ING-DiBa, Revolut, N26)",
            "asset_classes_included": ["Checking / Payment Cash Accounts", "Overdraft / Credit Liabilities"],
            "asset_classes_excluded": ["Stocks", "ETFs", "Crypto", "Real Estate", "Brokerage Holdings"],
            "min_transaction_date": str(date_bounds[0]),
            "max_transaction_date": str(date_bounds[1]),
            "as_of_date": "2026-11-30",
            "consent_window_months": 24,
        },
        "regulatory_policy": {
            "jurisdiction": "Germany (§ 34f / § 34d GewO) & EU (MiFID II / GDPR / PSD2)",
            "hard_line": "Provide factual financial information only. Never recommend buying, selling, allocating, or switching into specific securities, ETFs, currencies, or crypto assets.",
        },
        "certified_marts": {
            "analytics_marts.mart_unified_wealth_ledger": {
                "grain": "1 row = 1 backward-reconstructed opening_balance OR 1 deduplicated bank transaction across ING-DiBa, Revolut, and N26",
                "columns": [
                    "transaction_id",
                    "account_fingerprint",
                    "institution_name",
                    "account_name",
                    "account_type",
                    "balance_sheet_class",
                    "booking_date",
                    "value_date",
                    "year_month",
                    "booking_status",
                    "entry_type",
                    "counterparty_name",
                    "merchant_category",
                    "spend_tier",
                    "is_contractual_fixed_cost",
                    "bank_transaction_code",
                    "signed_amount_eur",
                    "account_running_balance_eur",
                    "currency",
                ],
                "rules": [
                    "CRITICAL STOCK vs FLOW RULE:",
                    "1. For CURRENT BALANCES / ASSETS / LIABILITIES (Stock): SUM(signed_amount_eur) WHERE booking_status = 'booked' (MUST INCLUDE entry_type = 'opening_balance' AND 'internal_transfer').",
                    "   - Liquid Cash Assets: WHERE booking_status = 'booked' AND balance_sheet_class = 'Cash Asset'",
                    "   - Total Liabilities (positive magnitude): ABS(SUM(signed_amount_eur)) WHERE booking_status = 'booked' AND balance_sheet_class = 'Liability'",
                    "   - Net Cash Worth (after debt payoff): SUM(signed_amount_eur) WHERE booking_status = 'booked'",
                    "2. For PERIOD INCOME / SPENDING / CASHFLOW / SAVINGS RATE (Flow): MUST filter WHERE booking_status = 'booked' AND entry_type = 'external_transaction' (NEVER include opening_balance or internal_transfer!).",
                    "   - Spending is negative in signed_amount_eur; use ABS(SUM(signed_amount_eur)) or SUM(-signed_amount_eur) for positive spend totals.",
                    "   - Core Living Spend = spend_tier IN ('Essential', 'Discretionary') (excludes 'One-Time Capex').",
                    "   - Multi-month Savings Rate = 100.0 * SUM(signed_amount_eur) / SUM(CASE WHEN spend_tier = 'Income' THEN signed_amount_eur ELSE 0 END) (weighted ratio, never AVG of monthly rates).",
                ],
            }
        },
        "certified_metrics": {
            "total_liquid_cash_eur": {
                "sql": "SELECT ROUND(SUM(signed_amount_eur), 2) AS total_liquid_cash_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND balance_sheet_class = 'Cash Asset'",
                "definition": "Current total liquid cash across positive-balance accounts (ING-DiBa + Revolut), reconstructed from opening_balance + all booked flows.",
            },
            "net_cash_after_liabilities_eur": {
                "sql": "SELECT ROUND(SUM(signed_amount_eur), 2) AS net_cash_worth_eur, ROUND(SUM(CASE WHEN balance_sheet_class='Cash Asset' THEN signed_amount_eur ELSE 0 END), 2) AS liquid_cash_eur, ROUND(ABS(SUM(CASE WHEN balance_sheet_class='Liability' THEN signed_amount_eur ELSE 0 END)), 2) AS liabilities_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked'",
                "definition": "Total Net Cash Worth across all 3 banks (Liquid Cash €8,650.87 minus N26 Liability €1,250.50 = €7,400.37).",
            },
            "total_3m_external_income_eur": {
                "sql": "SELECT ROUND(SUM(signed_amount_eur), 2) AS total_3m_income_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND entry_type = 'external_transaction' AND spend_tier = 'Income'",
                "definition": "True external income (salary + bonus) over Sep–Nov 2026, strictly excluding opening_balance rows and internal self-transfers.",
            },
            "emergency_fund_runway_months": {
                "sql": "WITH cash AS (SELECT SUM(signed_amount_eur) AS liquid_cash_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND balance_sheet_class = 'Cash Asset'), burn AS (SELECT AVG(m_spend) AS avg_essential_burn_eur FROM (SELECT year_month, SUM(-signed_amount_eur) AS m_spend FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND entry_type = 'external_transaction' AND spend_tier = 'Essential' GROUP BY year_month)) SELECT ROUND(cash.liquid_cash_eur / burn.avg_essential_burn_eur, 2) AS runway_months, ROUND(cash.liquid_cash_eur, 2) AS liquid_cash_eur, ROUND(burn.avg_essential_burn_eur, 2) AS avg_essential_burn_eur FROM cash, burn",
                "definition": "Liquid Cash (€8,650.87) divided by average monthly Essential Core Burn (€1,778.83/mo; Housing, Utilities, Groceries).",
            },
            "core_living_spend_mom_pct": {
                "sql": "WITH m AS (SELECT year_month, SUM(-signed_amount_eur) AS core_spend FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND entry_type = 'external_transaction' AND spend_tier IN ('Essential', 'Discretionary') AND year_month IN ('2026-10', '2026-11') GROUP BY year_month) SELECT ROUND(100.0 * (MAX(CASE WHEN year_month='2026-11' THEN core_spend END) - MAX(CASE WHEN year_month='2026-10' THEN core_spend END)) / MAX(CASE WHEN year_month='2026-10' THEN core_spend END), 2) AS core_mom_pct, ROUND(MAX(CASE WHEN year_month='2026-10' THEN core_spend END), 2) AS oct_core_eur, ROUND(MAX(CASE WHEN year_month='2026-11' THEN core_spend END), 2) AS nov_core_eur FROM m",
                "definition": "Month-over-month % change in Core Living Spend (Essential + Discretionary) from Oct to Nov 2026, excluding One-Time Capex (€2,499 MacBook Pro) and pending holds.",
            },
            "overall_weighted_savings_rate_pct": {
                "sql": "SELECT ROUND(100.0 * SUM(signed_amount_eur) / SUM(CASE WHEN spend_tier = 'Income' THEN signed_amount_eur ELSE 0 END), 2) AS overall_savings_rate_pct, ROUND(SUM(signed_amount_eur), 2) AS net_cashflow_3m_eur, ROUND(SUM(CASE WHEN spend_tier = 'Income' THEN signed_amount_eur ELSE 0 END), 2) AS total_income_3m_eur FROM analytics_marts.mart_unified_wealth_ledger WHERE booking_status = 'booked' AND entry_type = 'external_transaction'",
                "definition": "Weighted 3-month savings rate: SUM(external net cashflow) / SUM(external income), excluding opening_balance, internal_transfers, and pending holds.",
            },
        },
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return output_path


if __name__ == "__main__":
    out = export_semantic_manifest()
    print(f"Exported semantic manifest v3 -> {out}")
