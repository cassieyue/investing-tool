"""
Unit tests for data/options_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from db import connection
import config


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


# ── schema ──────────────────────────────────────────────────────────────────

def test_options_chains_table_has_expected_columns(tmp_db):
    rows = connection.fetchall("PRAGMA table_info(options_chains)", db_path=tmp_db)
    columns = {r["name"] for r in rows}
    expected = {
        "ticker", "expiration", "option_type", "strike", "last_price", "bid",
        "ask", "volume", "open_interest", "implied_volatility", "in_the_money",
        "snapshot_date",
    }
    assert expected.issubset(columns)


# ── _kept_expirations ──────────────────────────────────────────────────────────

def test_kept_expirations_filters_by_day_window():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-22", "2026-07-31", "2026-08-07", "2026-08-25", "2026-11-20"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-22", "2026-07-31", "2026-08-07"]


def test_kept_expirations_excludes_past_dates():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-10", "2026-07-25"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-25"]


def test_kept_expirations_empty_when_none_within_window():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-12-01"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == []


def test_kept_expirations_includes_expiration_on_as_of_date():
    from datetime import date
    from data.options_ingestion import _kept_expirations
    available = ["2026-07-21"]
    kept = _kept_expirations(available, date(2026, 7, 21), 30)
    assert kept == ["2026-07-21"]


# ── _chain_rows ──────────────────────────────────────────────────────────────

def test_chain_rows_converts_calls_dataframe():
    from data.options_ingestion import _chain_rows
    df = pd.DataFrame([
        {"strike": 180.0, "lastPrice": 4.5, "bid": 4.4, "ask": 4.6,
         "volume": 120, "openInterest": 500, "impliedVolatility": 0.28,
         "inTheMoney": False},
    ])
    rows = _chain_rows("XLK", "2026-08-07", "call", df, "2026-07-21")
    assert rows == [
        ("XLK", "2026-08-07", "call", 180.0, 4.5, 4.4, 4.6, 120, 500, 0.28, 0, "2026-07-21")
    ]


def test_chain_rows_handles_missing_volume_and_open_interest():
    from data.options_ingestion import _chain_rows
    df = pd.DataFrame([
        {"strike": 200.0, "lastPrice": 1.0, "bid": 0.9, "ask": 1.1,
         "volume": float("nan"), "openInterest": float("nan"),
         "impliedVolatility": 0.35, "inTheMoney": True},
    ])
    rows = _chain_rows("XLK", "2026-08-07", "call", df, "2026-07-21")
    assert rows[0][7] is None    # volume
    assert rows[0][8] is None    # open_interest
    assert rows[0][10] == 1      # in_the_money


def test_chain_rows_returns_empty_list_for_empty_dataframe():
    from data.options_ingestion import _chain_rows
    df = pd.DataFrame(columns=["strike", "lastPrice", "bid", "ask", "volume",
                                "openInterest", "impliedVolatility", "inTheMoney"])
    rows = _chain_rows("XLK", "2026-08-07", "put", df, "2026-07-21")
    assert rows == []


# ── refresh ───────────────────────────────────────────────────────────────────

class _FakeChain:
    def __init__(self, calls_df, puts_df):
        self.calls = calls_df
        self.puts = puts_df


class _FakeYfTicker:
    """Stand-in for yf.Ticker(symbol) — .options and .option_chain(exp)."""

    def __init__(self, options, chains):
        self._options = options
        self._chains = chains  # dict: expiration -> _FakeChain

    @property
    def options(self):
        return self._options

    def option_chain(self, expiration):
        return self._chains[expiration]


def _seed_security(ticker, tmp_db):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?)",
        (ticker, ticker, "equity", 1, "2026-01-01", "2026-01-01"),
        db_path=tmp_db,
    )


def _one_row_chain():
    calls = pd.DataFrame([
        {"strike": 100.0, "lastPrice": 2.0, "bid": 1.9, "ask": 2.1, "volume": 10,
         "openInterest": 50, "impliedVolatility": 0.3, "inTheMoney": False},
    ])
    puts = pd.DataFrame([
        {"strike": 95.0, "lastPrice": 1.5, "bid": 1.4, "ask": 1.6, "volume": 5,
         "openInterest": 20, "impliedVolatility": 0.32, "inTheMoney": False},
    ])
    return _FakeChain(calls, puts)


def test_refresh_loads_calls_and_puts_for_kept_expirations(tmp_db):
    _seed_security("AAA", tmp_db)
    fake_ticker = _FakeYfTicker(
        options=("2026-07-31",),
        chains={"2026-07-31": _one_row_chain()},
    )
    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["AAA"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=fake_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        result = refresh(universe="sp500", max_days_out=30)

    assert result == {"tickers_processed": 1, "contracts_loaded": 2, "failed": []}
    rows = connection.fetchall(
        "SELECT option_type, strike FROM options_chains WHERE ticker='AAA' ORDER BY option_type",
        db_path=tmp_db,
    )
    assert [(r["option_type"], r["strike"]) for r in rows] == [("call", 100.0), ("put", 95.0)]


def test_refresh_skips_ticker_with_no_expirations_in_window(tmp_db):
    _seed_security("BBB", tmp_db)
    fake_ticker = _FakeYfTicker(options=("2026-12-01",), chains={})
    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["BBB"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=fake_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        result = refresh(universe="sp500", max_days_out=30)

    assert result == {"tickers_processed": 1, "contracts_loaded": 0, "failed": []}


def test_refresh_records_failed_ticker_and_continues(tmp_db):
    _seed_security("CCC", tmp_db)
    _seed_security("DDD", tmp_db)

    def _ticker_factory(symbol):
        if symbol == "CCC":
            raise RuntimeError("no options listed")
        return _FakeYfTicker(options=("2026-07-31",), chains={"2026-07-31": _one_row_chain()})

    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["CCC", "DDD"]), \
         patch("data.options_ingestion.yf.Ticker", side_effect=_ticker_factory), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        result = refresh(universe="sp500", max_days_out=30)

    assert result["failed"] == ["CCC"]
    assert result["tickers_processed"] == 1
    assert result["contracts_loaded"] == 2

    alert = connection.fetchone(
        "SELECT alert_type, ticker FROM alerts WHERE ticker='CCC'", db_path=tmp_db
    )
    assert alert["alert_type"] == "api_error"


def test_refresh_replaces_prior_rows_on_rerun(tmp_db):
    _seed_security("EEE", tmp_db)
    fake_ticker = _FakeYfTicker(
        options=("2026-07-31",), chains={"2026-07-31": _one_row_chain()}
    )
    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["EEE"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=fake_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        refresh(universe="sp500", max_days_out=30)
        refresh(universe="sp500", max_days_out=30)

    rows = connection.fetchall(
        "SELECT * FROM options_chains WHERE ticker='EEE'", db_path=tmp_db
    )
    assert len(rows) == 2  # 1 call + 1 put, not duplicated by the second run


def test_refresh_preserves_prior_rows_when_insert_fails(tmp_db):
    """
    A ticker's second refresh() gets a malformed chain (strike=None), which
    violates options_chains.strike's NOT NULL constraint and raises inside
    executemany. The delete + insert must be atomic: the ticker is still
    marked failed, but its previously-good rows must NOT be lost.
    """
    _seed_security("FFF", tmp_db)
    good_ticker = _FakeYfTicker(
        options=("2026-07-31",), chains={"2026-07-31": _one_row_chain()}
    )

    bad_calls = pd.DataFrame([
        {"strike": None, "lastPrice": 2.0, "bid": 1.9, "ask": 2.1, "volume": 10,
         "openInterest": 50, "impliedVolatility": 0.3, "inTheMoney": False},
    ])
    bad_puts = pd.DataFrame(columns=[
        "strike", "lastPrice", "bid", "ask", "volume", "openInterest",
        "impliedVolatility", "inTheMoney",
    ])
    bad_ticker = _FakeYfTicker(
        options=("2026-07-31",),
        chains={"2026-07-31": _FakeChain(bad_calls, bad_puts)},
    )

    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["FFF"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=good_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        first = refresh(universe="sp500", max_days_out=30)

    assert first == {"tickers_processed": 1, "contracts_loaded": 2, "failed": []}

    with patch("data.options_ingestion.security_master.get_active_tickers",
               return_value=["FFF"]), \
         patch("data.options_ingestion.yf.Ticker", return_value=bad_ticker), \
         patch("data.options_ingestion.date") as mock_date:
        mock_date.today.return_value = date(2026, 7, 21)
        from data.options_ingestion import refresh
        second = refresh(universe="sp500", max_days_out=30)

    assert second["failed"] == ["FFF"]

    rows = connection.fetchall(
        "SELECT * FROM options_chains WHERE ticker='FFF'", db_path=tmp_db
    )
    assert len(rows) == 2  # original good rows preserved, not lost


# ── get_chain ─────────────────────────────────────────────────────────────────

def _seed_chain_row(tmp_db, ticker, expiration, option_type, strike):
    connection.execute(
        "INSERT INTO options_chains "
        "(ticker, expiration, option_type, strike, last_price, bid, ask, "
        " volume, open_interest, implied_volatility, in_the_money, snapshot_date) "
        "VALUES (?,?,?,?,2.0,1.9,2.1,10,50,0.3,0,'2026-07-21')",
        (ticker, expiration, option_type, strike),
        db_path=tmp_db,
    )


def test_get_chain_filters_by_ticker(tmp_db):
    _seed_security("FFF", tmp_db)
    _seed_security("GGG", tmp_db)
    _seed_chain_row(tmp_db, "FFF", "2026-07-31", "call", 100.0)
    _seed_chain_row(tmp_db, "GGG", "2026-07-31", "call", 200.0)

    from data.options_ingestion import get_chain
    rows = get_chain("FFF")

    assert len(rows) == 1
    assert rows[0]["ticker"] == "FFF"
    assert rows[0]["strike"] == 100.0


def test_get_chain_filters_by_expiration_when_given(tmp_db):
    _seed_security("HHH", tmp_db)
    _seed_chain_row(tmp_db, "HHH", "2026-07-31", "call", 100.0)
    _seed_chain_row(tmp_db, "HHH", "2026-08-07", "call", 105.0)

    from data.options_ingestion import get_chain
    rows = get_chain("HHH", expiration="2026-08-07")

    assert len(rows) == 1
    assert rows[0]["expiration"] == "2026-08-07"


def test_get_chain_returns_empty_list_when_no_rows(tmp_db):
    _seed_security("III", tmp_db)
    from data.options_ingestion import get_chain
    rows = get_chain("III")

    assert rows == []
