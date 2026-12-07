-- Certified Gold Mart: Clean Booked External Transactions (Zero-PII)
-- Excludes pending authorizations and internal transfers; safe for category spend queries

select
    t.transaction_id,
    t.account_fingerprint,
    a.institution_name,
    a.account_name,
    t.booking_date,
    t.year_month,
    t.merchant_name,
    t.merchant_category,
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
