-- Single Certified Gold Mart: Zero-PII Unified Cross-Bank Wealth Ledger
-- Grain: 1 row = 1 opening balance entry OR 1 deduplicated bank transaction across all 3 banks (ING-DiBa, Revolut, N26)
-- Accounting identity:
--   opening_balance = closingBooked - SUM(booked transactions incl. internal transfers)
--   Therefore, for every bank: SUM(signed_amount_eur) WHERE booking_status = 'booked' == exact closingBooked balance!

with booked_balances as (
    select
        a.account_fingerprint,
        a.institution_name,
        a.account_name,
        a.account_type,
        a.currency,
        b.amount_eur as closing_booked_eur,
        b.reference_date,
        case when b.amount_eur < 0 then 'Liability' else 'Cash Asset' end as balance_sheet_class
    from {{ ref('stg_gocardless_accounts') }} a
    inner join {{ ref('stg_gocardless_balances') }} b
        on a.account_fingerprint = b.account_fingerprint
    where b.balance_type = 'closingBooked'
      and b.credit_limit_included = false
),

booked_tx_sums as (
    select
        account_fingerprint,
        coalesce(sum(signed_amount_eur), 0.0) as period_booked_net_eur
    from {{ ref('stg_gocardless_transactions') }}
    where booking_status = 'booked'
    group by account_fingerprint
),

opening_rows as (
    select
        'open-' || lower(replace(bb.institution_name, ' ', '-')) as transaction_id,
        bb.account_fingerprint,
        bb.institution_name,
        bb.account_name,
        bb.account_type,
        bb.balance_sheet_class,
        date '2026-08-31' as booking_date,
        date '2026-08-31' as value_date,
        '2026-08' as year_month,
        'booked' as booking_status,
        'opening_balance' as entry_type,
        'Opening Balance (Backward Reconstructed)' as counterparty_name,
        'Opening Balance' as merchant_category,
        'Opening Balance' as spend_tier,
        false as is_contractual_fixed_cost,
        'OPENING-BAL' as bank_transaction_code,
        round(bb.closing_booked_eur - coalesce(ts.period_booked_net_eur, 0.0), 2) as signed_amount_eur,
        bb.currency
    from booked_balances bb
    left join booked_tx_sums ts
        on bb.account_fingerprint = ts.account_fingerprint
),

tx_rows as (
    select
        t.transaction_id,
        t.account_fingerprint,
        bb.institution_name,
        bb.account_name,
        bb.account_type,
        bb.balance_sheet_class,
        t.booking_date,
        t.booking_date as value_date,
        t.year_month,
        t.booking_status,
        case
            when t.is_internal_transfer then 'internal_transfer'
            else 'external_transaction'
        end as entry_type,
        t.merchant_name as counterparty_name,
        t.merchant_category,
        case
            when t.is_internal_transfer then 'Internal Transfer'
            when t.inflow_amount_eur > 0 then 'Income'
            when t.merchant_category in ('Housing', 'Utilities', 'Groceries') then 'Essential'
            when t.merchant_category in ('Dining', 'Fitness') then 'Discretionary'
            when t.merchant_category in ('Electronics') then 'One-Time Capex'
            else 'Discretionary'
        end as spend_tier,
        (
            t.booking_status = 'booked'
            and not t.is_internal_transfer
            and t.merchant_category in ('Housing', 'Utilities', 'Fitness')
            and t.spend_amount_eur > 0
        ) as is_contractual_fixed_cost,
        t.bank_transaction_code,
        round(t.signed_amount_eur, 2) as signed_amount_eur,
        t.currency
    from {{ ref('stg_gocardless_transactions') }} t
    inner join booked_balances bb
        on t.account_fingerprint = bb.account_fingerprint
),

combined as (
    select * from opening_rows
    union all
    select * from tx_rows
)

select
    transaction_id,
    account_fingerprint,
    institution_name,
    account_name,
    account_type,
    balance_sheet_class,
    booking_date,
    value_date,
    year_month,
    booking_status,
    entry_type,
    counterparty_name,
    merchant_category,
    spend_tier,
    is_contractual_fixed_cost,
    bank_transaction_code,
    signed_amount_eur,
    case
        when booking_status = 'booked' then
            round(
                sum(case when booking_status = 'booked' then signed_amount_eur else 0.0 end) over (
                    partition by account_fingerprint
                    order by booking_date asc, case when entry_type = 'opening_balance' then 0 else 1 end asc, transaction_id asc
                    rows between unbounded preceding and current row
                ),
                2
            )
        else null
    end as account_running_balance_eur,
    currency
from combined
order by booking_date asc, institution_name asc, transaction_id asc
