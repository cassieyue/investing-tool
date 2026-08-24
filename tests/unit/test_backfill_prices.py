"""
Unit tests for backfill_prices.py's gap-detection and orchestration.
Tests find_price_gap_tickers() against a real temp DB.
Tests run() with mocked price_ingestion.bulk_load() to verify orchestration.
"""
from unittest.mock import patch, MagicMock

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


def test_find_price_gap_tickers_covers_all_four_universes(tmp_db):
    import backfill_prices

    _seed_security(tmp_db, "EQUITY_GAP", "all_us_equity")
    _seed_security(tmp_db, "ETF_GAP", "all_us_etf")
    _seed_security(tmp_db, "FUND_GAP", "mutual_fund")
    _seed_security(tmp_db, "^GAPIDX", "global_index")

    result = backfill_prices.find_price_gap_tickers()

    assert set(result) == {"EQUITY_GAP", "ETF_GAP", "FUND_GAP", "^GAPIDX"}


def test_run_calls_bulk_load_with_gap_tickers_and_years(tmp_db):
    import backfill_prices

    # Seed two gap tickers so find_price_gap_tickers returns non-empty list
    _seed_security(tmp_db, "GAP1", "all_us_equity")
    _seed_security(tmp_db, "GAP2", "all_us_etf")

    # Mock price_ingestion.bulk_load to return a known dict
    fake_result = {"loaded": 42, "failed": ["FAILED_TICKER"]}
    with patch.object(backfill_prices, "price_ingestion") as mock_pi:
        mock_pi.bulk_load.return_value = fake_result

        result = backfill_prices.run(years=5)

    # Verify bulk_load was called with the gap tickers and years=5
    mock_pi.bulk_load.assert_called_once()
    call_args = mock_pi.bulk_load.call_args
    assert set(call_args[0][0]) == {"GAP1", "GAP2"}  # First positional arg: tickers list
    assert call_args[1]["years"] == 5  # Keyword arg: years

    # Verify run() returns the same dict from bulk_load
    assert result == fake_result
