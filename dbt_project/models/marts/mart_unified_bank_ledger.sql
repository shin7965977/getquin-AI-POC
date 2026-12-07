-- Certified Gold Mart: Unified 3-Bank Ledger (ING-DiBa, Revolut, N26)
-- Combines each bank's Opening Balance + all deduplicated booked transactions
-- (external transactions AND internal transfers) so that:
--   1. SUM(signed_amount_eur) GROUP BY institution_name == exact current bank balance
--   2. SUM(signed_amount_eur) across all rows == exact Net Cash Assets (€7,400.37)
--   3. Filtering entry_type = 'external_transaction' yields exact external cashflow

with booked_txns as (
    select
        t.transaction_id as entry_id,
        t.account_fingerprint,
        a.institution_name,
        a.account_name,
        t.booking_date,
        t.year_month,
        case
            when t.is_internal_transfer then 'internal_transfer'
            else 'external_transaction'
        end as entry_type,
        t.merchant_name as description,
        t.merchant_category,
        case
            when t.is_internal_transfer then 'Internal Transfer'
            when t.inflow_amount_eur > 0 then 'Income'
            when t.merchant_category in ('Housing', 'Utilities', 'Groceries') then 'Essential'
            when t.merchant_category in ('Dining', 'Fitness') then 'Discretionary'
            when t.merchant_category in ('Electronics') then 'One-Time Capex'
            else 'Discretionary'
        end as spend_tier,
        (not t.is_internal_transfer and t.merchant_category in ('Housing', 'Utilities', 'Fitness') and t.spend_amount_eur > 0) as is_contractual_fixed_cost,
        round(t.signed_amount_eur, 2) as signed_amount_eur,
        t.currency
    from {{ ref('stg_gocardless_transactions') }} t
    inner join {{ ref('stg_gocardless_accounts') }} a
        on t.account_fingerprint = a.account_fingerprint
    where t.booking_status = 'booked'
),

tx_net_by_account as (
    select
        account_fingerprint,
        round(sum(signed_amount_eur), 2) as net_tx_sum_eur
    from booked_txns
    group by account_fingerprint
),

opening_balances as (
    select
        'opening-' || b.account_fingerprint as entry_id,
        b.account_fingerprint,
        b.institution_name,
        b.account_name,
        date '2026-08-31' as booking_date,
        '2026-08' as year_month,
        'opening_balance' as entry_type,
        'Opening Balance (' || b.institution_name || ')' as description,
        'Opening Balance' as merchant_category,
        'Opening Balance' as spend_tier,
        false as is_contractual_fixed_cost,
        round(b.closing_booked_eur - coalesce(n.net_tx_sum_eur, 0.0), 2) as signed_amount_eur,
        b.currency
    from {{ ref('mart_account_balances') }} b
    left join tx_net_by_account n
        on b.account_fingerprint = n.account_fingerprint
)

select * from opening_balances
union all
select * from booked_txns
order by booking_date desc, institution_name, entry_id
