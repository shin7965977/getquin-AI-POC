-- Deduplicated account balances mapped to canonical Zero-PII account_fingerprint

with account_map as (
    select
        account_id,
        substr(sha256(iban), 1, 16) as account_fingerprint
    from {{ source('raw_gocardless', 'raw_accounts') }}
),

joined as (
    select
        m.account_fingerprint,
        b.balance_type,
        cast(b.amount as double) as amount_eur,
        b.currency,
        cast(b.credit_limit_included as boolean) as credit_limit_included,
        cast(b.reference_date as date) as reference_date,
        row_number() over (
            partition by m.account_fingerprint, b.balance_type, b.reference_date
            order by b.account_id asc
        ) as rn
    from {{ source('raw_gocardless', 'raw_balances') }} b
    inner join account_map m
        on b.account_id = m.account_id
)

select
    account_fingerprint,
    balance_type,
    amount_eur,
    currency,
    credit_limit_included,
    reference_date
from joined
where rn = 1
