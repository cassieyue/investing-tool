"""
Unit tests for data/etf_info_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_etf(tmp_db, ticker, fund_category_date=None):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at, fund_category_date)
           VALUES (?, ?, 'etf', 1, '2026-01-01', '2026-01-01', ?)""",
        (ticker, ticker, fund_category_date),
        db_path=tmp_db,
    )


def _fake_ticker(info: dict) -> MagicMock:
    mock = MagicMock()
    mock.info = info
    return mock


def test_enriches_etf_with_meaningful_data(tmp_db):
    import data.etf_info_ingestion as mod
    _seed_etf(tmp_db, "XLK")

    fake_info = {
        "category": "Technology", "fundFamily": "State Street",
        "totalAssets": 1.0e11, "morningStarOverallRating": None,
        "netExpenseRatio": 0.08, "dividendRate": 1.2,
        "fundInceptionDate": 914803200,  # 1998-12-16 UTC
        "longBusinessSummary": "Tracks the tech sector index.",
    }
    with patch.object(mod, "yf") as mock_yf, patch.object(config, "DB_PATH", tmp_db):
        mock_yf.Ticker.return_value = _fake_ticker(fake_info)
        result = mod.refresh_etf_info()

    assert result["enriched"] == 1
    row = connection.fetchone("SELECT * FROM securities WHERE ticker='XLK'", db_path=tmp_db)
    assert row["fund_category"] == "Technology"
    assert row["fund_family"] == "State Street"
    assert row["aum"] == 1.0e11
    assert row["expense_ratio"] == 0.08
    assert row["fund_category_date"] == date.today().isoformat()


def test_soft_failure_marks_visited_without_hard_failure(tmp_db):
    """No aum and no ms_rating → soft failure, ticker marked visited, not in `failed`."""
    import data.etf_info_ingestion as mod
    _seed_etf(tmp_db, "GHOST")

    with patch.object(mod, "yf") as mock_yf, patch.object(config, "DB_PATH", tmp_db):
        mock_yf.Ticker.return_value = _fake_ticker({})
        result = mod.refresh_etf_info()

    assert result["enriched"] == 0
    assert result["skipped"] == 1
    assert result["failed"] == []
    row = connection.fetchone("SELECT fund_category_date FROM securities WHERE ticker='GHOST'", db_path=tmp_db)
    assert row["fund_category_date"] == date.today().isoformat()


def test_stale_gate_skips_recently_enriched_ticker(tmp_db):
    """A ticker enriched within stale_days should not be re-fetched."""
    import data.etf_info_ingestion as mod
    recent = date.today().isoformat()
    _seed_etf(tmp_db, "FRESH", fund_category_date=recent)

    with patch.object(mod, "yf") as mock_yf, patch.object(config, "DB_PATH", tmp_db):
        result = mod.refresh_etf_info(stale_days=30)

    mock_yf.Ticker.assert_not_called()
    assert result["enriched"] == 0
    assert result["skipped"] == 0  # not even counted — filtered out by the SQL query itself


def test_hard_failure_on_exception_is_recorded(tmp_db):
    import data.etf_info_ingestion as mod
    _seed_etf(tmp_db, "BROKEN")

    with patch.object(mod, "yf") as mock_yf, patch.object(config, "DB_PATH", tmp_db):
        mock_yf.Ticker.side_effect = Exception("network error")
        result = mod.refresh_etf_info()

    assert result["failed"] == ["BROKEN"]
