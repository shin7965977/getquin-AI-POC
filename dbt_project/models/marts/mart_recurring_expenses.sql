-- Certified Gold Mart: True Recurring Expenses (Zero-PII)
-- Identifies expenses recurring across >= 2 distinct months (excludes one-time purchases)

with expense_agg as (
    select
        merchant_name,
        merchant_category,
        count(distinct year_month) as active_months,
        count(*) as payment_count,
        round(avg(spend_amount_eur), 2) as avg_monthly_spend_eur,
        round(sum(spend_amount_eur), 2) as total_3m_spend_eur,
        min(booking_date) as first_seen_date,
        max(booking_date) as last_seen_date
    from {{ ref('mart_transactions_clean') }}
    where spend_amount_eur > 0
      and merchant_category not in ('Dining', 'Groceries')
    group by merchant_name, merchant_category
)

select
    merchant_name,
    merchant_category,
    active_months,
    payment_count,
    avg_monthly_spend_eur,
    total_3m_spend_eur,
    first_seen_date,
    last_seen_date
from expense_agg
where active_months >= 2
order by total_3m_spend_eur desc
