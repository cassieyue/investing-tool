"""
Unit tests for data/corporate_actions_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from datetime import date, timedelta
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


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _fake_actions_df(rows: dict) -> pd.DataFrame:
    """rows: {date_str: (dividend, split_ratio)}"""
    dates = list(rows.keys())
    dividends = [rows[d][0] for d in dates]
    splits = [rows[d][1] for d in dates]
    return pd.DataFrame(
        {"Dividends": dividends, "Stock Splits": splits},
        index=pd.to_datetime(dates),
    )


def _fake_ticker(actions_df: pd.DataFrame) -> MagicMock:
    mock = MagicMock()
    mock.actions = actions_df
    return mock


def test_refresh_inserts_split_and_dividend_rows(tmp_db):
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    actions = _fake_actions_df({
        "2026-02-15": (0.0, 4.0),   # a 4:1 split, no dividend that day
        "2026-05-10": (0.24, 0.0),  # a dividend, no split that day
    })

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        result = mod.refresh(["AAPL"])

    assert result["updated"] == 1
    assert result["failed"] == []
    rows = connection.fetchall(
        "SELECT action_date, action_type, value FROM corporate_actions WHERE ticker='AAPL' ORDER BY action_date",
        db_path=tmp_db,
    )
    assert len(rows) == 2
    assert rows[0]["action_date"] == "2026-02-15"
    assert rows[0]["action_type"] == "split"
    assert rows[0]["value"] == pytest.approx(4.0)
    assert rows[1]["action_date"] == "2026-05-10"
    assert rows[1]["action_type"] == "dividend"
    assert rows[1]["value"] == pytest.approx(0.24)


def test_refresh_ignores_zero_rows(tmp_db):
    """A date with neither a split nor a dividend (both 0.0) must not insert a row."""
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    actions = _fake_actions_df({"2026-02-15": (0.0, 0.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        mod.refresh(["AAPL"])

    rows = connection.fetchall("SELECT * FROM corporate_actions WHERE ticker='AAPL'", db_path=tmp_db)
    assert rows == []


def test_stale_gate_skips_recently_attempted_ticker(tmp_db):
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "MSFT")
    connection.execute(
        "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker='MSFT'",
        (date.today().isoformat(),),
        db_path=tmp_db,
    )

    with patch.object(mod, "yf") as mock_yf:
        result = mod.refresh(["MSFT"])

    mock_yf.Ticker.assert_not_called()
    assert result["skipped"] == 1


def test_insert_or_ignore_prevents_duplicate_rows_on_reattempt(tmp_db):
    """
    A ticker re-attempted after the stale window has passed must not create
    duplicate corporate_actions rows for an action already recorded.
    """
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    stale_date = (date.today() - timedelta(days=91)).isoformat()
    connection.execute(
        "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker='AAPL'",
        (stale_date,), db_path=tmp_db,
    )
    actions = _fake_actions_df({"2026-02-15": (0.0, 4.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        mod.refresh(["AAPL"])
        # Reset the attempted_at back past the stale window to force a second real attempt
        connection.execute(
            "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker='AAPL'",
            (stale_date,), db_path=tmp_db,
        )
        mod.refresh(["AAPL"])

    rows = connection.fetchall("SELECT * FROM corporate_actions WHERE ticker='AAPL'", db_path=tmp_db)
    assert len(rows) == 1


def test_failed_ticker_still_gets_attempt_stamped(tmp_db):
    """
    Regression: a ticker that fails every time must still have
    corporate_actions_attempted_at stamped, otherwise it stays at the front
    of the never-attempted queue forever and permanently stalls the rotation.
    """
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "DELISTED")

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.side_effect = Exception("network error")
        result = mod.refresh(["DELISTED"])

    assert result["failed"] == ["DELISTED"]
    row = connection.fetchone(
        "SELECT corporate_actions_attempted_at FROM securities WHERE ticker='DELISTED'",
        db_path=tmp_db,
    )
    assert row["corporate_actions_attempted_at"] == date.today().isoformat()


def test_successful_ticker_gets_attempt_stamped(tmp_db):
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    actions = _fake_actions_df({"2026-02-15": (0.0, 4.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        mod.refresh(["AAPL"])

    row = connection.fetchone(
        "SELECT corporate_actions_attempted_at FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["corporate_actions_attempted_at"] == date.today().isoformat()


def test_one_ticker_failure_does_not_abort_multi_ticker_batch(tmp_db):
    """
    Global Constraint: one ticker's failure must never abort the batch.
    The existing single-ticker failure test doesn't actually prove this for
    a multi-ticker batch — this one does.
    """
    import data.corporate_actions_ingestion as mod
    _seed_security(tmp_db, "BAD")
    _seed_security(tmp_db, "GOOD")
    good_actions = _fake_actions_df({"2026-02-15": (0.0, 4.0)})

    def _side_effect(ticker):
        if ticker == "BAD":
            raise Exception("network error")
        return _fake_ticker(good_actions)

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.side_effect = _side_effect
        result = mod.refresh(["BAD", "GOOD"])

    assert result["failed"] == ["BAD"]
    assert result["updated"] == 1
    rows = connection.fetchall(
        "SELECT action_date, action_type, value FROM corporate_actions WHERE ticker='GOOD'",
        db_path=tmp_db,
    )
    assert len(rows) == 1
    assert rows[0]["action_date"] == "2026-02-15"
    assert rows[0]["action_type"] == "split"
    assert rows[0]["value"] == pytest.approx(4.0)


def test_max_tickers_budget_stops_early(tmp_db):
    import data.corporate_actions_ingestion as mod
    for t in ("A", "B", "C"):
        _seed_security(tmp_db, t)
    actions = _fake_actions_df({"2026-02-15": (0.0, 4.0)})

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker(actions)
        result = mod.refresh(["A", "B", "C"], max_tickers=2)

    assert result["updated"] == 2
    assert result["budget_hit"] is True
