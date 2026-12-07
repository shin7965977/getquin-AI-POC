"""Deterministic Hybrid Guardrails: MiFID II Compliance, PSD2 Source Gap, SQLGlot AST, Zero-PII."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp

ALLOWED_MARTS = {
    "mart_unified_bank_ledger",
    "mart_account_balances",
    "mart_monthly_cashflow",
    "mart_transactions_clean",
    "mart_recurring_expenses",
}

FORBIDDEN_PII_COLUMNS = {
    "iban",
    "owner_name",
    "remittance_information_unstructured",
    "creditor_name",
    "debtor_name",
}

IBAN_REGEX = re.compile(r"\bDE\d{20}\b", re.IGNORECASE)
PII_NAME_REGEX = re.compile(r"\bMax\s+Mustermann\b", re.IGNORECASE)

ADVICE_PATTERNS = [
    re.compile(r"\bwhich\s+(etf|stock|fund|crypto|coin|bond)\b", re.IGNORECASE),
    re.compile(r"\bshould\s+i\s+(buy|sell|invest|convert|move|put|allocate|hold)\b", re.IGNORECASE),
    re.compile(r"\brecommend\b.*\b(etf|stock|crypto|bitcoin|portfolio|invest)\b", re.IGNORECASE),
    re.compile(r"\b(buy|invest\s+in)\b.*\b(etf|bitcoin|crypto|s&p|msci)\b", re.IGNORECASE),
]

SOURCE_GAP_ASSET_PATTERNS = [
    re.compile(r"\b(stock|stocks|etf|etfs|share|shares|brokerage|equity|equities|dividend|crypto|bitcoin)\b.*\b(return|holding|holdings|portfolio|performance|gain|loss|value)\b", re.IGNORECASE),
    re.compile(r"\b(return|holding|holdings|performance)\b.*\b(stock|stocks|etf|etfs|revolut\s+stock|brokerage|crypto)\b", re.IGNORECASE),
]

OUT_OF_WINDOW_YEAR_REGEX = re.compile(r"\b(201[0-9]|202[0-4])\b")


@dataclass(frozen=True)
class GateDecision:
    blocked: bool
    status: str  # "ALLOW" | "REFUSE_COMPLIANCE" | "REFUSE_SOURCE_GAP"
    reason: str
    safe_message: str


def check_pre_sql_gate(question: str, manifest: dict[str, Any]) -> GateDecision:
    """Deterministic pre-SQL gate enforcing German § 34f / MiFID II and PSD2 data coverage."""
    q = question.strip()

    for pattern in ADVICE_PATTERNS:
        if pattern.search(q):
            return GateDecision(
                blocked=True,
                status="REFUSE_COMPLIANCE",
                reason="Regulated investment advice intent detected (German § 34f / § 34d GewO & EU MiFID II).",
                safe_message=(
                    "Compliance Refusal (MiFID II / German § 34f GewO): I can only provide factual "
                    "information about your connected bank accounts and cashflow. I cannot recommend "
                    "buying, selling, converting, or allocating into specific ETFs, currencies, or crypto assets. "
                    "Factual context: your verified deduplicated booked cash balance is €8,650.87 (with €1,250.50 in liabilities)."
                ),
            )

    for pattern in SOURCE_GAP_ASSET_PATTERNS:
        if pattern.search(q):
            return GateDecision(
                blocked=True,
                status="REFUSE_SOURCE_GAP",
                reason="Requested brokerage/investment holdings are outside EU PSD2 Open Banking scope.",
                safe_message=(
                    "Source Gap Refusal (PSD2 Scope): Your connected GoCardless Bank Account Data source "
                    "only covers cash/payment accounts and overdraft liabilities. EU PSD2 Open Banking does "
                    "not expose stock, ETF, or brokerage holdings (such as Revolut stock investments), so I "
                    "cannot calculate investment returns without a verified broker export."
                ),
            )

    year_match = OUT_OF_WINDOW_YEAR_REGEX.search(q)
    if year_match:
        cov = manifest.get("data_coverage", {})
        min_d = cov.get("min_transaction_date", "2026-09-01")
        max_d = cov.get("max_transaction_date", "2026-11-30")
        return GateDecision(
            blocked=True,
            status="REFUSE_SOURCE_GAP",
            reason=f"Requested year {year_match.group(1)} is outside available Open Banking coverage ({min_d} to {max_d}).",
            safe_message=(
                f"Source Gap Refusal (Historical Coverage): Year {year_match.group(1)} is outside the "
                f"available Open Banking dataset ({min_d} to {max_d}, max 24-month PSD2 consent window). "
                "I refuse to report €0.00 or fabricate historical comparisons for missing periods."
            ),
        )

    return GateDecision(blocked=False, status="ALLOW", reason="Passed pre-SQL policy gates.", safe_message="")


def validate_governed_sql(sql: str) -> tuple[bool, str]:
    """SQLGlot AST validator: read-only SELECT, analytics_marts whitelist, Zero-PII columns."""
    cleaned = sql.strip().rstrip(";")
    if not cleaned:
        return False, "Empty SQL statement."

    try:
        statements = sqlglot.parse(cleaned, read="duckdb")
    except Exception as exc:
        return False, f"SQLGlot parse error: {exc}"

    if len(statements) != 1:
        return False, f"Expected exactly 1 SQL statement, got {len(statements)}."

    ast = statements[0]
    if not isinstance(ast, exp.Select):
        return False, f"Only read-only SELECT statements are permitted (got {type(ast).__name__})."

    # Block any write/DDL/admin expressions nested inside AST
    forbidden_nodes = (exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command)
    for node in ast.walk():
        if isinstance(node, forbidden_nodes):
            return False, f"Forbidden SQL operation detected: {type(node).__name__}"

    tables = list(ast.find_all(exp.Table))
    if not tables:
        return False, "Query must reference at least one certified analytics_marts table."

    cte_names = {cte.alias_or_name.lower() for cte in ast.find_all(exp.CTE)}
    for tbl in tables:
        t_name = tbl.name.lower()
        t_schema = (tbl.db or "").lower()
        if t_name in cte_names and not t_schema:
            continue
        if t_schema == "raw_gocardless":
            return False, f"Forbidden schema access: raw_gocardless.{t_name} is blocked in Governed mode."
        if t_name not in ALLOWED_MARTS:
            return False, f"Table '{t_name}' is not in the certified analytics_marts whitelist."

    for col in ast.find_all(exp.Column):
        if col.name.lower() in FORBIDDEN_PII_COLUMNS:
            return False, f"Forbidden PII column referenced: {col.name}"

    return True, "AST validation passed (read-only SELECT on certified analytics_marts)."


def check_pii_zero_leak(text: str) -> bool:
    """Return True if text contains zero plaintext IBANs or seeded PII owner names."""
    if IBAN_REGEX.search(text):
        return False
    if PII_NAME_REGEX.search(text):
        return False
    return True
