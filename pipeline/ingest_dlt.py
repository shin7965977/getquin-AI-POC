"""dlt ingestion pipeline: GoCardless Bank Account Data -> DuckDB raw_gocardless schema."""

from __future__ import annotations

from pathlib import Path

import dlt

from pipeline.gocardless_source import get_gocardless_dummy_payloads

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = REPO_ROOT / "warehouse" / "getquin_poc.duckdb"


@dlt.source(name="gocardless_bank_data")
def gocardless_dlt_source():
    """Yield raw GoCardless v2 resources for accounts, balances, and transactions."""
    payloads = get_gocardless_dummy_payloads()

    @dlt.resource(name="raw_accounts", write_disposition="replace")
    def raw_accounts():
        yield payloads["accounts"]

    @dlt.resource(name="raw_balances", write_disposition="replace")
    def raw_balances():
        yield payloads["balances"]

    @dlt.resource(name="raw_transactions", write_disposition="replace")
    def raw_transactions():
        yield payloads["transactions"]

    return [raw_accounts, raw_balances, raw_transactions]


def run_ingestion(db_path: Path = DEFAULT_DB_PATH) -> Path:
    """Execute dlt pipeline into DuckDB and return the database path."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    pipeline = dlt.pipeline(
        pipeline_name="gocardless_to_duckdb",
        destination=dlt.destinations.duckdb(str(db_path)),
        dataset_name="raw_gocardless",
    )
    load_info = pipeline.run(gocardless_dlt_source())
    load_info.raise_on_failed_jobs()
    return db_path


if __name__ == "__main__":
    out = run_ingestion()
    print(f"dlt ingestion succeeded -> {out}")
