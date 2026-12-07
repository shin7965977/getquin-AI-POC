-- Certified Gold Mart: Deduplicated Account Balances (Zero-PII)
-- Locks to `closingBooked` with `credit_limit_included = false`
-- Separates positive Cash Assets from negative Liabilities

with booked_balances as (
    select
        account_fingerprint,
        amount_eur as closing_booked_eur,
        currency,
        reference_date
    from {{ ref('stg_gocardless_balances') }}
    where balance_type = 'closingBooked'
      and credit_limit_included = false
)

select
    a.account_fingerprint,
    a.institution_name,
    a.account_name,
    a.account_type,
    a.currency,
    a.had_duplicate_connection,
    a.connection_count,
    b.reference_date,
    round(b.closing_booked_eur, 2) as closing_booked_eur,
    case
        when b.closing_booked_eur >= 0 then round(b.closing_booked_eur, 2)
        else 0.0
    end as cash_asset_eur,
    case
        when b.closing_booked_eur < 0 then round(abs(b.closing_booked_eur), 2)
        else 0.0
    end as liability_eur,
    case
        when b.closing_booked_eur < 0 then 'Liability'
        else 'Cash Asset'
    end as balance_sheet_class
from {{ ref('stg_gocardless_accounts') }} a
inner join booked_balances b
    on a.account_fingerprint = b.account_fingerprint
order by a.institution_name
