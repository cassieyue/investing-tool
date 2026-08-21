"""
Unit tests for data/estimates_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _fake_estimate_df(avg_by_period: dict) -> pd.DataFrame:
    return pd.DataFrame({"avg": avg_by_period}).rename_axis("period")


def _fake_ticker(earnings_df, revenue_df) -> MagicMock:
    mock = MagicMock()
    mock.earnings_estimate = earnings_df
    mock.revenue_estimate = revenue_df
    return mock


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def test_refresh_writes_next_quarter_and_next_year(tmp_db):
    import data.estimates_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    earnings = _fake_estimate_df({"0q": 1.9, "+1q": 2.9, "0y": 8.8, "+1y": 9.5})
    revenue = _fake_estimate_df({"0q": 1e11, "+1q": 1.5e11, "0y": 4.7e11, "+1y": 5.2e11})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(earnings, revenue)
        result = mod.refresh(["AAPL"])

    assert result["updated"] == 1
    rows = connection.fetchall("SELECT * FROM estimates WHERE ticker='AAPL' ORDER BY period_type", db_path=tmp_db)
    assert len(rows) == 2
    next_q = next(r for r in rows if r["period_type"] == "next_quarter")
    next_y = next(r for r in rows if r["period_type"] == "next_year")
    assert next_q["eps_est"] == pytest.approx(2.9)
    assert next_q["revenue_est"] == pytest.approx(1.5e11)
    assert next_y["eps_est"] == pytest.approx(9.5)


def test_no_estimate_data_counts_as_failure(tmp_db):
    import data.estimates_ingestion as mod
    _seed_security(tmp_db, "DELISTED")
    empty = pd.DataFrame()

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(empty, empty)
        result = mod.refresh(["DELISTED"])

    assert result["failed"] == ["DELISTED"]
    assert result["updated"] == 0


def test_stale_gate_skips_recently_attempted_ticker(tmp_db):
    import data.estimates_ingestion as mod
    _seed_security(tmp_db, "MSFT")
    connection.execute(
        "UPDATE securities SET estimates_attempted_at=? WHERE ticker='MSFT'",
        (date.today().isoformat(),),
        db_path=tmp_db,
    )

    with patch.object(mod, "yf") as mock_yf:
        result = mod.refresh(["MSFT"])

    mock_yf.Ticker.assert_not_called()
    assert result["skipped"] == 1


def test_failed_ticker_still_gets_attempt_stamped(tmp_db):
    """
    Regression: a ticker that fails every time must still have
    estimates_attempted_at stamped, otherwise it stays at the front of the
    never-attempted queue forever and permanently stalls the nightly rotation.
    """
    import data.estimates_ingestion as mod
    _seed_security(tmp_db, "DELISTED")
    empty = pd.DataFrame()

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(empty, empty)
        result = mod.refresh(["DELISTED"])

    assert result["failed"] == ["DELISTED"]
    row = connection.fetchone(
        "SELECT estimates_attempted_at FROM securities WHERE ticker='DELISTED'",
        db_path=tmp_db,
    )
    assert row["estimates_attempted_at"] == date.today().isoformat()


def test_successful_ticker_gets_attempt_stamped(tmp_db):
    import data.estimates_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    earnings = _fake_estimate_df({"+1q": 2.9, "+1y": 9.5})
    revenue = _fake_estimate_df({"+1q": 1.5e11, "+1y": 5.2e11})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(earnings, revenue)
        mod.refresh(["AAPL"])

    row = connection.fetchone(
        "SELECT estimates_attempted_at FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["estimates_attempted_at"] == date.today().isoformat()


def test_max_tickers_budget_stops_early(tmp_db):
    import data.estimates_ingestion as mod
    for t in ("A", "B", "C"):
        _seed_security(tmp_db, t)
    earnings = _fake_estimate_df({"+1q": 1.0, "+1y": 1.0})
    revenue = _fake_estimate_df({"+1q": 1e9, "+1y": 1e9})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(earnings, revenue)
        result = mod.refresh(["A", "B", "C"], max_tickers=2)

    assert result["updated"] == 2
    assert result["budget_hit"] is True
