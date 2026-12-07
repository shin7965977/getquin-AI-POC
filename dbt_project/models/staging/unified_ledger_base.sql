-- Baseline Clean View: Same unified ledger rows WITHOUT governed semantic labels
-- (no entry_type, no spend_tier, no balance_sheet_class, no is_contractual_fixed_cost)

select
    transaction_id,
    institution_name,
    account_name,
    account_type,
    booking_date,
    value_date,
    year_month,
    booking_status,
    counterparty_name,
    merchant_category,
    bank_transaction_code,
    signed_amount_eur,
    account_running_balance_eur,
    currency
from {{ ref('mart_unified_wealth_ledger') }}
