-- Certified Gold Mart: Monthly Financial Health & Spend Tiers (Zero-PII)
-- Separates Essential, Discretionary, One-Time Capex, and Contractual Fixed Costs

select
    year_month,
    round(sum(inflow_amount_eur), 2) as total_inflow_eur,
    round(sum(spend_amount_eur), 2) as total_outflow_eur,
    round(sum(case when spend_tier = 'Essential' then spend_amount_eur else 0.0 end), 2) as essential_spend_eur,
    round(sum(case when spend_tier = 'Discretionary' then spend_amount_eur else 0.0 end), 2) as discretionary_spend_eur,
    round(sum(case when spend_tier = 'One-Time Capex' then spend_amount_eur else 0.0 end), 2) as onetime_capex_eur,
    round(sum(case when spend_tier in ('Essential', 'Discretionary') then spend_amount_eur else 0.0 end), 2) as core_living_spend_eur,
    round(sum(case when is_contractual_fixed_cost then spend_amount_eur else 0.0 end), 2) as fixed_cost_eur,
    round(sum(signed_amount_eur), 2) as net_cashflow_eur,
    round(100.0 * sum(signed_amount_eur) / nullif(sum(inflow_amount_eur), 0), 2) as monthly_savings_rate_pct,
    count(*) as booked_external_tx_count
from {{ ref('mart_transactions_clean') }}
group by year_month
order by year_month
