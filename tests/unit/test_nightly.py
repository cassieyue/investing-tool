"""
Unit tests for jobs/nightly.py's ticker-ordering helpers.
No network access — these are pure SQL-query functions.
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


def _seed_equity(tmp_db, ticker, active=1):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', ?, '2026-01-01', '2026-01-01')""",
        (ticker, ticker, active), db_path=tmp_db,
    )


def test_financials_ordered_tickers_puts_never_fetched_first(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "OLD")   # has a stale financials row
    _seed_equity(tmp_db, "NEW")   # never fetched
    _seed_equity(tmp_db, "RECENT")  # has a recent financials row
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date) VALUES ('OLD', '2025-Q1', 'quarterly', '2025-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date) VALUES ('RECENT', '2026-Q2', 'quarterly', '2026-06-01')",
        db_path=tmp_db,
    )

    result = nightly._financials_ordered_tickers()

    assert result == ["NEW", "OLD", "RECENT"]


def test_financials_ordered_tickers_excludes_inactive_and_non_equity(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "ACTIVE")
    _seed_equity(tmp_db, "INACTIVE", active=0)
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES ('SPY', 'SPDR S&P 500', 'etf', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )

    result = nightly._financials_ordered_tickers()

    assert result == ["ACTIVE"]


def test_estimates_ordered_tickers_puts_never_fetched_first(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "OLD")
    _seed_equity(tmp_db, "NEW")
    connection.execute(
        "INSERT INTO estimates (ticker, period_type, updated_date) VALUES ('OLD', 'next_quarter', '2026-01-01')",
        db_path=tmp_db,
    )

    result = nightly._estimates_ordered_tickers()

    assert result == ["NEW", "OLD"]
