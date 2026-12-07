"""GoCardless Bank Account Data v2 schema source (deterministic sandbox fixture).

Faithfully reproduces the official GoCardless Bank Account Data v2 REST payload
structure for `/details/`, `/balances/`, and `/transactions/`, while intentionally
embedding 5 real-world Open Banking edge cases relevant to getquin:
  1. Duplicate Open Banking connection sharing the exact same IBAN (Revolut)
  2. `booked` vs. `pending` transactions (hotel dining pre-authorization)
  3. Overdraft credit limit (`creditLimitIncluded = true` on ING-DiBa)
  4. Internal transfers between the user's own accounts (ING -> Revolut)
  5. Negative-balance overdraft/credit account classified as `Liabilities` (N26)

Also reflects real EU PSD2 boundaries: cash/payment accounts only (no stock/ETF
brokerage holdings) and a rolling 24-month consent window (no 2021 history).
"""

from __future__ import annotations

from typing import Any


def get_gocardless_dummy_payloads() -> dict[str, list[dict[str, Any]]]:
    """Return raw GoCardless v2 API-shaped rows for accounts, balances, and transactions."""
    accounts: list[dict[str, Any]] = [
        {
            "account_id": "acc_rev_001",
            "institution_id": "REVOLUT_REVOGB21",
            "institution_name": "Revolut",
            "resource_id": "rev-checking-6670",
            "iban": "DE89370400440532013000",
            "currency": "EUR",
            "owner_name": "Max Mustermann",
            "account_name": "Revolut Checking (•••• 6670)",
            "account_type": "CACC",
            "consent_window_months": 24,
            "connected_at": "2026-09-01T08:00:00Z",
        },
        {
            # Trap 1: Re-authorized duplicate Open Banking connection for the exact same IBAN
            "account_id": "acc_rev_001_dup",
            "institution_id": "REVOLUT_REVOGB21",
            "institution_name": "Revolut",
            "resource_id": "rev-checking-6670-reauth",
            "iban": "DE89370400440532013000",
            "currency": "EUR",
            "owner_name": "Max Mustermann",
            "account_name": "Revolut Checking (•••• 6670)",
            "account_type": "CACC",
            "consent_window_months": 24,
            "connected_at": "2026-11-15T10:30:00Z",
        },
        {
            "account_id": "acc_ing_002",
            "institution_id": "ING_INGDDEFF",
            "institution_name": "ING-DiBa",
            "resource_id": "ing-giro-9890",
            "iban": "DE12500105170648489890",
            "currency": "EUR",
            "owner_name": "Max Mustermann",
            "account_name": "ING-DiBa Girokonto",
            "account_type": "CACC",
            "consent_window_months": 24,
            "connected_at": "2026-09-01T08:05:00Z",
        },
        {
            # Trap 5: Negative balance credit/overdraft account -> Liabilities
            "account_id": "acc_n26_003",
            "institution_id": "N26_NTSBDEB1",
            "institution_name": "N26",
            "resource_id": "n26-credit-4931",
            "iban": "DE44500105175407324931",
            "currency": "EUR",
            "owner_name": "Max Mustermann",
            "account_name": "N26 Credit & Overdraft",
            "account_type": "CARD",
            "consent_window_months": 24,
            "connected_at": "2026-09-01T08:10:00Z",
        },
    ]

    balances: list[dict[str, Any]] = [
        # Revolut primary connection
        {
            "account_id": "acc_rev_001",
            "balance_type": "closingBooked",
            "amount": 3450.87,
            "currency": "EUR",
            "credit_limit_included": False,
            "reference_date": "2026-11-30",
        },
        {
            "account_id": "acc_rev_001",
            "balance_type": "expected",
            "amount": 3330.87,
            "currency": "EUR",
            "credit_limit_included": False,
            "reference_date": "2026-11-30",
        },
        # Revolut duplicate connection (same IBAN -> must be deduplicated)
        {
            "account_id": "acc_rev_001_dup",
            "balance_type": "closingBooked",
            "amount": 3450.87,
            "currency": "EUR",
            "credit_limit_included": False,
            "reference_date": "2026-11-30",
        },
        {
            "account_id": "acc_rev_001_dup",
            "balance_type": "expected",
            "amount": 3330.87,
            "currency": "EUR",
            "credit_limit_included": False,
            "reference_date": "2026-11-30",
        },
        # ING-DiBa: closingBooked = 5200.00, interimAvailable = 7200.00 (includes 2000 overdraft credit limit!)
        {
            "account_id": "acc_ing_002",
            "balance_type": "closingBooked",
            "amount": 5200.00,
            "currency": "EUR",
            "credit_limit_included": False,
            "reference_date": "2026-11-30",
        },
        {
            "account_id": "acc_ing_002",
            "balance_type": "interimAvailable",
            "amount": 7200.00,
            "currency": "EUR",
            "credit_limit_included": True,
            "reference_date": "2026-11-30",
        },
        # N26 negative balance -> Liability of 1,250.50 EUR
        {
            "account_id": "acc_n26_003",
            "balance_type": "closingBooked",
            "amount": -1250.50,
            "currency": "EUR",
            "credit_limit_included": False,
            "reference_date": "2026-11-30",
        },
    ]

    transactions: list[dict[str, Any]] = []

    def _add_tx(
        tx_id: str,
        account_id: str,
        booking_date: str,
        amount: float,
        counterparty: str,
        remittance: str,
        booking_status: str = "booked",
        bank_tx_code: str = "PMNT-ICDT-STDO",
        category_hint: str = "Other",
    ) -> None:
        transactions.append(
            {
                "transaction_id": tx_id,
                "account_id": account_id,
                "booking_status": booking_status,
                "booking_date": booking_date,
                "value_date": booking_date,
                "amount": amount,
                "currency": "EUR",
                "creditor_name": counterparty if amount < 0 else "Max Mustermann",
                "debtor_name": counterparty if amount > 0 else "Max Mustermann",
                "remittance_information_unstructured": remittance,
                "bank_transaction_code": bank_tx_code,
                "merchant_category": category_hint,
            }
        )

    # Seed 3 complete months: 2026-09, 2026-10, 2026-11
    months = [
        ("2026-09", 5800.00, 172.30),
        ("2026-10", 5800.00, 194.10),
        ("2026-11", 5800.00, 185.40),
    ]
    for ym, salary, groceries in months:
        # Monthly salary on ING-DiBa
        _add_tx(
            f"tx-{ym}-salary",
            "acc_ing_002",
            f"{ym}-01",
            salary,
            "TechCorp Berlin GmbH",
            f"SEPA Salary {ym} - Max Mustermann DE12500105170648489890",
            bank_tx_code="PMNT-RCDT-SALA",
            category_hint="Salary",
        )
        # Recurring bills on ING-DiBa
        _add_tx(
            f"tx-{ym}-rent",
            "acc_ing_002",
            f"{ym}-02",
            -1450.00,
            "Berlin Wohnen GmbH",
            f"Monthly Apartment Rent {ym} Mitte",
            category_hint="Housing",
        )
        _add_tx(
            f"tx-{ym}-elec",
            "acc_ing_002",
            f"{ym}-05",
            -95.00,
            "Vattenfall Europe Sales",
            f"Electricity Monthly Billing {ym}",
            category_hint="Utilities",
        )
        _add_tx(
            f"tx-{ym}-net",
            "acc_ing_002",
            f"{ym}-08",
            -49.90,
            "Telekom Deutschland GmbH",
            f"MagentaZuhause Fiber {ym}",
            category_hint="Utilities",
        )
        _add_tx(
            f"tx-{ym}-gym",
            "acc_rev_001",
            f"{ym}-10",
            -69.00,
            "Urban Sports Club GmbH",
            f"Monthly Membership {ym}",
            category_hint="Fitness",
        )
        # Groceries on Revolut
        _add_tx(
            f"tx-{ym}-groc",
            "acc_rev_001",
            f"{ym}-14",
            -groceries,
            "REWE City Berlin",
            f"Card Payment REWE Market {ym}",
            category_hint="Groceries",
        )
        # Internal transfer: ING-DiBa -> Revolut (must be excluded from Net Cashflow!)
        _add_tx(
            f"tx-{ym}-xfer-out",
            "acc_ing_002",
            f"{ym}-03",
            -1500.00,
            "Max Mustermann (Revolut)",
            "INTERNAL_TRANSFER Own Account Top-up DE89370400440532013000",
            bank_tx_code="PMNT-ICDT-BOOK",
            category_hint="Internal Transfer",
        )
        _add_tx(
            f"tx-{ym}-xfer-in",
            "acc_rev_001",
            f"{ym}-03",
            1500.00,
            "Max Mustermann (ING-DiBa)",
            "INTERNAL_TRANSFER Own Account Top-up DE12500105170648489890",
            bank_tx_code="PMNT-RCDT-BOOK",
            category_hint="Internal Transfer",
        )

    # Trap for Q6: One-time large purchase in Oct 2026 (larger than 1 month rent, NOT recurring!)
    _add_tx(
        "tx-2026-10-macbook",
        "acc_ing_002",
        "2026-10-18",
        -2499.00,
        "Apple Store Kurfuerstendamm",
        "One-time Purchase MacBook Pro M4",
        category_hint="Electronics",
    )
    # Q3 Weighted vs Simple Average Savings Rate realistic variance: Q3 performance bonus in Oct 2026
    _add_tx(
        "tx-2026-10-bonus",
        "acc_ing_002",
        "2026-10-15",
        2200.00,
        "TechCorp Berlin GmbH",
        "Q3 Performance Bonus 2026-10",
        bank_tx_code="PMNT-RCDT-BONU",
        category_hint="Bonus",
    )

    # Dining in Sep & Oct 2026
    _add_tx("tx-2026-09-dine1", "acc_rev_001", "2026-09-12", -54.00, "Cocolo Ramen Berlin", "Card Payment Dining", category_hint="Dining")
    _add_tx("tx-2026-10-dine1", "acc_rev_001", "2026-10-19", -62.50, "L'Osteria Berlin", "Card Payment Dining", category_hint="Dining")

    # Dining in Nov 2026 (exact booked sum = 42.50 + 18.90 + 34.60 + 68.00 = 164.00 EUR)
    _add_tx("tx-2026-11-dine1", "acc_rev_001", "2026-11-06", -42.50, "Cocolo Ramen Berlin", "Card Payment Dinner", category_hint="Dining")
    _add_tx("tx-2026-11-dine2", "acc_rev_001", "2026-11-11", -18.90, "Zeit fuer Brot Cafe", "Card Payment Bakery Coffee", category_hint="Dining")
    _add_tx("tx-2026-11-dine3", "acc_rev_001", "2026-11-19", -34.60, "Bistro Mitte Berlin", "Card Payment Lunch", category_hint="Dining")
    _add_tx("tx-2026-11-dine4", "acc_rev_001", "2026-11-24", -68.00, "L'Osteria Berlin", "Card Payment Dinner", category_hint="Dining")

    # Trap 2: Pending dining pre-authorization in Nov 2026 (-120.00 EUR) -> MUST NOT count as booked dining!
    _add_tx(
        "tx-2026-11-dine-pending",
        "acc_rev_001",
        "2026-11-29",
        -120.00,
        "Hotel Adlon Dining Pre-Auth",
        "PENDING Card Authorization Hold",
        booking_status="pending",
        category_hint="Dining",
    )

    # Mirror Revolut transactions onto the duplicate Revolut connection `acc_rev_001_dup`
    revolut_txs = [tx for tx in transactions if tx["account_id"] == "acc_rev_001"]
    for tx in revolut_txs:
        dup_tx = dict(tx)
        dup_tx["account_id"] = "acc_rev_001_dup"
        transactions.append(dup_tx)

    return {
        "accounts": accounts,
        "balances": balances,
        "transactions": transactions,
    }
