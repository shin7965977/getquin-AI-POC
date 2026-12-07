-- Zero-PII Deduplicated Transactions:
-- 1. Maps every transaction to canonical `account_fingerprint`
-- 2. Deduplicates mirrored transactions from duplicate Open Banking connections
-- 3. Strips PII (`owner_name`, raw IBANs in remittance memos)
-- 4. Flags internal self-transfers so Net Cashflow never double-counts transfers

with account_map as (
    select
        account_id,
        substr(sha256(iban), 1, 16) as account_fingerprint
    from {{ source('raw_gocardless', 'raw_accounts') }}
),

deduped as (
    select
        m.account_fingerprint,
        t.transaction_id,
        lower(t.booking_status) as booking_status,
        cast(t.booking_date as date) as booking_date,
        strftime(cast(t.booking_date as date), '%Y-%m') as year_month,
        cast(t.amount as double) as signed_amount_eur,
        t.currency,
        case
            when cast(t.amount as double) < 0 then t.creditor_name
            else t.debtor_name
        end as merchant_name,
        t.merchant_category,
        t.bank_transaction_code,
        (
            upper(coalesce(t.remittance_information_unstructured, '')) like '%INTERNAL_TRANSFER%'
            or lower(coalesce(t.merchant_category, '')) = 'internal transfer'
        ) as is_internal_transfer,
        row_number() over (
            partition by m.account_fingerprint, t.transaction_id
            order by t.account_id asc
        ) as rn
    from {{ source('raw_gocardless', 'raw_transactions') }} t
    inner join account_map m
        on t.account_id = m.account_id
)

select
    account_fingerprint,
    transaction_id,
    booking_status,
    booking_date,
    year_month,
    signed_amount_eur,
    case when signed_amount_eur < 0 then abs(signed_amount_eur) else 0.0 end as spend_amount_eur,
    case when signed_amount_eur > 0 then signed_amount_eur else 0.0 end as inflow_amount_eur,
    currency,
    merchant_name,
    merchant_category,
    bank_transaction_code,
    is_internal_transfer
from deduped
where rn = 1
