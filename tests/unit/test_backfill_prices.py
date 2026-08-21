"""
Unit tests for backfill_prices.py's gap-detection query.
No network access — price_ingestion.bulk_load() is mocked in run()'s test.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker, tag):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker), db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES (?, ?, '2026-01-01')",
        (ticker, tag), db_path=tmp_db,
    )


def test_find_price_gap_tickers_excludes_covered(tmp_db):
    import backfill_prices

    _seed_security(tmp_db, "COVERED", "all_us_equity")
    _seed_security(tmp_db, "GAP", "all_us_equity")
    connection.execute(
        "INSERT INTO prices (ticker, date, adj_close) VALUES ('COVERED', '2026-08-01', 100.0)",
        db_path=tmp_db,
    )

    result = backfill_prices.find_price_gap_tickers()

    assert result == ["GAP"]


def test_find_price_gap_tickers_covers_all_three_universes(tmp_db):
    import backfill_prices

    _seed_security(tmp_db, "EQUITY_GAP", "all_us_equity")
    _seed_security(tmp_db, "ETF_GAP", "all_us_etf")
    _seed_security(tmp_db, "FUND_GAP", "mutual_fund")

    result = backfill_prices.find_price_gap_tickers()

    assert set(result) == {"EQUITY_GAP", "ETF_GAP", "FUND_GAP"}
