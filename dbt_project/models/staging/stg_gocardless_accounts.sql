-- Zero-PII Staging Accounts:
-- 1. Hashes IBAN into deterministic `account_fingerprint` (GDPR minimization)
-- 2. Strips `owner_name` completely (Zero-PII)
-- 3. Deduplicates duplicate Open Banking connections sharing the same IBAN

with base as (
    select
        account_id,
        institution_id,
        institution_name,
        account_name,
        account_type,
        currency,
        consent_window_months,
        connected_at,
        substr(sha256(iban), 1, 16) as account_fingerprint,
        count(*) over (partition by sha256(iban)) as connection_count,
        row_number() over (
            partition by sha256(iban)
            order by connected_at asc, account_id asc
        ) as rn
    from {{ source('raw_gocardless', 'raw_accounts') }}
)

select
    account_fingerprint,
    account_id as canonical_account_id,
    institution_id,
    institution_name,
    account_name,
    account_type,
    currency,
    consent_window_months,
    connection_count,
    (connection_count > 1) as had_duplicate_connection,
    connected_at
from base
where rn = 1
