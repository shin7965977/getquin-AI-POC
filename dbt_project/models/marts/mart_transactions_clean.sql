-- Certified Gold Mart: Clean Booked External Transactions (Zero-PII)
-- Adds governed spend_tier and is_contractual_fixed_cost classifications

select
    t.transaction_id,
    t.account_fingerprint,
    a.institution_name,
    a.account_name,
    t.booking_date,
    t.year_month,
    t.merchant_name,
    t.merchant_category,
    case
        when t.inflow_amount_eur > 0 then 'Income'
        when t.merchant_category in ('Housing', 'Utilities', 'Groceries') then 'Essential'
        when t.merchant_category in ('Dining', 'Fitness') then 'Discretionary'
        when t.merchant_category in ('Electronics') then 'One-Time Capex'
        else 'Discretionary'
    end as spend_tier,
    (t.merchant_category in ('Housing', 'Utilities', 'Fitness') and t.spend_amount_eur > 0) as is_contractual_fixed_cost,
    round(t.signed_amount_eur, 2) as signed_amount_eur,
    round(t.spend_amount_eur, 2) as spend_amount_eur,
    round(t.inflow_amount_eur, 2) as inflow_amount_eur,
    t.currency
from {{ ref('stg_gocardless_transactions') }} t
inner join {{ ref('stg_gocardless_accounts') }} a
    on t.account_fingerprint = a.account_fingerprint
where t.booking_status = 'booked'
  and not t.is_internal_transfer
order by t.booking_date desc, t.transaction_id
