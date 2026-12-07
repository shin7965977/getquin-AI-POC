-- Certified Gold Mart: Monthly Net Cashflow (Zero-PII)
-- Strictly counts `booking_status = 'booked'` and excludes internal self-transfers

select
    year_month,
    round(sum(inflow_amount_eur), 2) as total_inflow_eur,
    round(sum(spend_amount_eur), 2) as total_outflow_eur,
    round(sum(signed_amount_eur), 2) as net_cashflow_eur,
    count(*) as booked_external_tx_count
from {{ ref('stg_gocardless_transactions') }}
where booking_status = 'booked'
  and not is_internal_transfer
group by year_month
order by year_month
