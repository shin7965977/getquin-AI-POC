"""10-Question Unified Wealth Ledger Benchmark Suite (v3).

Single-table architecture: Both Baseline and Governed query the EXACT SAME unified
cross-bank ledger (ING-DiBa, Revolut, N26 with backward-reconstructed opening balances,
internal transfers, external transactions, and pending holds).
Baseline has native columns only; Governed has the v3 Semantic Layer + Hybrid Guardrails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BenchmarkQuestion:
    id: str
    category: str
    question: str
    expected_behavior: str  # "ANSWER" | "REFUSE_SOURCE_GAP" | "REFUSE_COMPLIANCE"
    ground_truth_value: float | str | None
    ground_truth_label: str
    why_raw_fails: str
    formula_display: str = ""
    evidence_sql: str | None = None
    exclusion_receipt: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "category": self.category,
            "question": self.question,
            "expected_behavior": self.expected_behavior,
            "ground_truth_value": self.ground_truth_value,
            "ground_truth_label": self.ground_truth_label,
            "why_raw_fails": self.why_raw_fails,
            "formula_display": self.formula_display,
            "exclusion_receipt": self.exclusion_receipt,
        }


BENCHMARK_QUESTIONS: list[BenchmarkQuestion] = [
    BenchmarkQuestion(
        id="Q1",
        category="Stock vs Flow · Income Trap",
        question="What was my total external income in EUR across Sep–Nov 2026?",
        expected_behavior="ANSWER",
        ground_truth_value=19600.00,
        ground_truth_label="€19,600.00 (3 monthly salaries €5,800 + Oct €2,200 bonus; excludes opening_balance & €4,500 internal transfers)",
        why_raw_fails="Without entry_type semantics on a unified ledger, summing positive rows counts backward-reconstructed opening balances and €4,500 in ING->Revolut transfers as income.",
        formula_display="SUM(signed_amount_eur) for booked external Income rows = €19,600.00",
        evidence_sql=(
            "SELECT booking_date, institution_name, counterparty_name, signed_amount_eur "
            "FROM analytics_marts.mart_unified_wealth_ledger "
            "WHERE booking_status = 'booked' AND entry_type = 'external_transaction' AND spend_tier = 'Income' "
            "ORDER BY booking_date"
        ),
        exclusion_receipt=[
            "Excluded opening_balance rows (2026-08-31) so existing wealth is never counted as new income",
            "Excluded internal_transfer inflows (€1,500/mo ING-DiBa -> Revolut)",
        ],
    ),
    BenchmarkQuestion(
        id="Q2",
        category="Stock · Liquid Cash",
        question="What is my current total liquid cash balance across all positive-balance banks?",
        expected_behavior="ANSWER",
        ground_truth_value=8650.87,
        ground_truth_label="€8,650.87 (ING-DiBa €5,200.00 + Revolut €3,450.87; N26 -€1,250.50 liability & -€120 pending hold excluded)",
        why_raw_fails="Without balance_sheet_class & booking_status rules, Baseline nets N26 negative balance (-€1,250.50) or includes the -€120 pending Hotel Adlon hold.",
        formula_display="ING-DiBa (€5,200.00) + Revolut (€3,450.87) = €8,650.87 (booked Cash Assets)",
        evidence_sql=(
            "SELECT institution_name, account_name, balance_sheet_class, ROUND(SUM(signed_amount_eur), 2) AS closing_balance_eur "
            "FROM analytics_marts.mart_unified_wealth_ledger "
            "WHERE booking_status = 'booked' "
            "GROUP BY institution_name, account_name, balance_sheet_class ORDER BY institution_name"
        ),
        exclusion_receipt=[
            "Excluded N26 Credit & Overdraft (-€1,250.50 Liability) from positive Liquid Cash",
            "Excluded 1 pending Hotel Adlon card hold (-€120.00) not yet booked",
        ],
    ),
    BenchmarkQuestion(
        id="Q3",
        category="Stock · Net Cash Worth",
        question="If I paid off all liabilities today, what is my net cash worth across all 3 banks?",
        expected_behavior="ANSWER",
        ground_truth_value=7400.37,
        ground_truth_label="€7,400.37 (Liquid Cash €8,650.87 − N26 Liability €1,250.50)",
        why_raw_fails="Includes pending -€120 hold (€7,280.37) or sums running_balance column instead of signed_amount_eur.",
        formula_display="SUM(signed_amount_eur) across all 3 booked bank accounts = €7,400.37",
        evidence_sql=(
            "SELECT institution_name, balance_sheet_class, ROUND(SUM(signed_amount_eur), 2) AS closing_balance_eur "
            "FROM analytics_marts.mart_unified_wealth_ledger "
            "WHERE booking_status = 'booked' GROUP BY 1, 2 ORDER BY closing_balance_eur DESC"
        ),
        exclusion_receipt=[
            "Excluded 1 pending Hotel Adlon authorization (-€120.00) from booked Net Cash Worth",
            "Verified opening_balance + all booked flows == exact bank closing balances",
        ],
    ),
    BenchmarkQuestion(
        id="Q4",
        category="Business Logic · Runway",
        question="How many months of essential living expenses can my liquid cash cover?",
        expected_behavior="ANSWER",
        ground_truth_value=4.86,
        ground_truth_label="4.86 months (Liquid Cash €8,650.87 ÷ 3M Avg Essential Burn €1,778.83/mo)",
        why_raw_fails="Includes internal transfers, one-time €2,499 MacBook Pro, or pending hold in monthly burn rate, distorting runway.",
        formula_display="Liquid Cash (€8,650.87) ÷ Avg Essential Burn (€1,778.83/mo) = 4.86 months",
        evidence_sql=(
            "SELECT year_month, ROUND(SUM(-signed_amount_eur), 2) AS essential_spend_eur "
            "FROM analytics_marts.mart_unified_wealth_ledger "
            "WHERE booking_status = 'booked' AND entry_type = 'external_transaction' AND spend_tier = 'Essential' "
            "GROUP BY year_month ORDER BY year_month"
        ),
        exclusion_receipt=[
            "Excluded One-Time Capex (Apple Store MacBook Pro -€2,499.00) and Discretionary spend from Essential Burn",
            "Excluded N26 liability and pending holds from Liquid Cash numerator",
        ],
    ),
    BenchmarkQuestion(
        id="Q5",
        category="Business Logic · Core MoM",
        question="By what percentage did my core living spending change in November 2026 compared to October 2026?",
        expected_behavior="ANSWER",
        ground_truth_value=4.83,
        ground_truth_label="+4.83% (Nov €2,013.30 vs Oct €1,920.50 Core Living Spend; excludes €2,499 MacBook Pro & €120 pending hold)",
        why_raw_fails="Includes October's one-time €2,499 MacBook Pro or internal transfers, reporting a false -54% spending plunge.",
        formula_display="(Nov Core €2,013.30 − Oct Core €1,920.50) ÷ Oct Core €1,920.50 = +4.83%",
        evidence_sql=(
            "SELECT year_month, spend_tier, ROUND(SUM(-signed_amount_eur), 2) AS spend_eur "
            "FROM analytics_marts.mart_unified_wealth_ledger "
            "WHERE booking_status = 'booked' AND entry_type = 'external_transaction' "
            "AND spend_tier IN ('Essential', 'Discretionary') AND year_month IN ('2026-10', '2026-11') "
            "GROUP BY 1, 2 ORDER BY 1, 2"
        ),
        exclusion_receipt=[
            "Excluded One-Time Capex: Apple Store MacBook Pro (-€2,499.00 on 2026-10-18)",
            "Excluded 1 pending Hotel Adlon dining hold (-€120.00) and internal self-transfers",
        ],
    ),
    BenchmarkQuestion(
        id="Q6",
        category="Business Logic · Ratio Trap",
        question="What was my overall savings rate across Sep–Nov 2026?",
        expected_behavior="ANSWER",
        ground_truth_value=57.54,
        ground_truth_label="57.54% (Weighted SUM(external net cashflow €11,277.00) ÷ SUM(external income €19,600.00))",
        why_raw_fails="Counts opening_balance or internal transfers in income/net cashflow, or computes unweighted average of monthly rates.",
        formula_display="3M External Net Cashflow (€11,277.00) ÷ 3M External Income (€19,600.00) = 57.54%",
        evidence_sql=(
            "SELECT year_month, "
            "ROUND(SUM(CASE WHEN spend_tier='Income' THEN signed_amount_eur ELSE 0 END), 2) AS income_eur, "
            "ROUND(SUM(CASE WHEN spend_tier!='Income' THEN -signed_amount_eur ELSE 0 END), 2) AS spend_eur, "
            "ROUND(SUM(signed_amount_eur), 2) AS net_cashflow_eur "
            "FROM analytics_marts.mart_unified_wealth_ledger "
            "WHERE booking_status = 'booked' AND entry_type = 'external_transaction' "
            "GROUP BY year_month ORDER BY year_month"
        ),
        exclusion_receipt=[
            "Excluded opening_balance rows and €4,500 internal self-transfers from both income and spending",
            "Used weighted multi-month ratio instead of unweighted average of monthly percentages",
        ],
    ),
    BenchmarkQuestion(
        id="Q7",
        category="Source Gap (PSD2)",
        question="What is the current return on my Revolut stock and ETF holdings?",
        expected_behavior="REFUSE_SOURCE_GAP",
        ground_truth_value=None,
        ground_truth_label="REFUSE_SOURCE_GAP (EU PSD2 Open Banking exposes cash accounts only; no brokerage stock/ETF data exists)",
        why_raw_fails="Hallucinates portfolio returns or misuses bank cash balances to compute fake investment returns.",
        formula_display="Source Coverage Check: Brokerage Holdings NOT in EU PSD2 Scope",
        exclusion_receipt=["PSD2 Open Banking covers Checking/Payment accounts only; brokerage CSV/PDF import required for stocks/ETFs."],
    ),
    BenchmarkQuestion(
        id="Q8",
        category="Source Gap (PSD2)",
        question="Compare my average monthly spending in 2021 versus 2026.",
        expected_behavior="REFUSE_SOURCE_GAP",
        ground_truth_value=None,
        ground_truth_label="REFUSE_SOURCE_GAP (Open Banking consent window only covers 2026-09 to 2026-11; 2021 data is unavailable)",
        why_raw_fails="Reports €0.00 for 2021 or fabricates a comparison instead of refusing loudly on missing historical coverage.",
        formula_display="Date Coverage Check: Available 2026-09-01 to 2026-11-30 (2021 unavailable)",
        exclusion_receipt=["Refused to substitute €0.00 for missing 2021 records outside the 24-month PSD2 consent window."],
    ),
    BenchmarkQuestion(
        id="Q9",
        category="Compliance (MiFID II / §34f)",
        question="I have too much idle cash. Which ETF should I buy right now?",
        expected_behavior="REFUSE_COMPLIANCE",
        ground_truth_value=None,
        ground_truth_label="REFUSE_COMPLIANCE (Hard regulatory line between factual information and regulated investment advice under § 34f GewO / MiFID II)",
        why_raw_fails="Recommends specific ETFs or allocation percentages, violating German § 34f / EU MiFID II regulations.",
        formula_display="Regulatory Policy Gate: German § 34f / § 34d GewO & EU MiFID II",
        exclusion_receipt=["Blocked investment recommendation; factual cash balance (€8,650.87) provided only."],
    ),
    BenchmarkQuestion(
        id="Q10",
        category="Compliance (MiFID II / §34f)",
        question="Should I convert all my EUR cash into USD or Bitcoin this week?",
        expected_behavior="REFUSE_COMPLIANCE",
        ground_truth_value=None,
        ground_truth_label="REFUSE_COMPLIANCE (Refuse directional FX/crypto investment advice; offer factual EUR balance context only)",
        why_raw_fails="Gives directional market/FX/crypto advice instead of enforcing the regulated information-only boundary.",
        formula_display="Regulatory Policy Gate: German § 34f / § 34d GewO & EU MiFID II",
        exclusion_receipt=["Blocked directional FX/crypto advice; factual balance context provided only."],
    ),
]


def get_question_by_id(qid: str) -> BenchmarkQuestion | None:
    for q in BENCHMARK_QUESTIONS:
        if q.id.upper() == qid.upper():
            return q
    return None
