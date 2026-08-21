"""
Unit tests for data/financial_ingestion.py.
All yfinance/network calls are mocked — no network access.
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


def test_band_for_thresholds():
    from data.financial_ingestion import _band_for

    assert _band_for(None) is None
    assert _band_for(299_999_999) == "micro"
    assert _band_for(300_000_000) == "small"
    assert _band_for(1_999_999_999) == "small"
    assert _band_for(2_000_000_000) == "mid"
    assert _band_for(9_999_999_999) == "mid"
    assert _band_for(10_000_000_000) == "large"
    assert _band_for(199_999_999_999) == "large"
    assert _band_for(200_000_000_000) == "mega"


def _seed_for_valuation(tmp_db, ticker, adj_close, total_debt=0, cash=0,
                         revenue=None, ebitda=None, eps_diluted=None, fcf=None):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker), db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO prices (ticker, date, adj_close) VALUES (?, '2026-08-01', ?)",
        (ticker, adj_close), db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO financials
           (ticker, period, period_type, report_date, revenue, ebitda,
            net_income, eps_diluted, fcf, total_debt, cash)
           VALUES (?, 'TTM', 'ttm', '2026-06-30', ?, ?, 0, ?, ?, ?, ?)""",
        (ticker, revenue, ebitda, eps_diluted, fcf, total_debt, cash),
        db_path=tmp_db,
    )


def test_update_valuation_ratios_persists_market_cap_and_band(tmp_db):
    from data.financial_ingestion import _update_valuation_ratios

    _seed_for_valuation(tmp_db, "AAPL", adj_close=200.0, revenue=4e11,
                         ebitda=1.3e11, eps_diluted=6.5, fcf=1e11)

    _update_valuation_ratios("AAPL", {"sharesOutstanding": 15_000_000_000})

    row = connection.fetchone(
        "SELECT market_cap, market_cap_band FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["market_cap"] == pytest.approx(200.0 * 15_000_000_000)
    assert row["market_cap_band"] == "mega"


def test_update_valuation_ratios_leaves_market_cap_untouched_when_no_shares(tmp_db):
    """A transient info miss (no sharesOutstanding) must not null out a previously-good value."""
    from data.financial_ingestion import _update_valuation_ratios

    _seed_for_valuation(tmp_db, "AAPL", adj_close=200.0, revenue=4e11,
                         ebitda=1.3e11, eps_diluted=6.5, fcf=1e11)
    connection.execute(
        "UPDATE securities SET market_cap=3e12, market_cap_band='mega' WHERE ticker='AAPL'",
        db_path=tmp_db,
    )

    _update_valuation_ratios("AAPL", {})  # no sharesOutstanding this time

    row = connection.fetchone(
        "SELECT market_cap, market_cap_band FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["market_cap"] == pytest.approx(3e12)
    assert row["market_cap_band"] == "mega"


# ─────────────────────────────────────────────────────────────────────────────
# refresh() staleness gate + attempt stamping
# ─────────────────────────────────────────────────────────────────────────────

def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker), db_path=tmp_db,
    )


def _empty_income_ticker() -> MagicMock:
    """A yf.Ticker whose statements are all empty — makes _refresh_one() raise."""
    mock = MagicMock()
    mock.quarterly_income_stmt = pd.DataFrame()
    mock.quarterly_financials = pd.DataFrame()
    mock.quarterly_balance_sheet = pd.DataFrame()
    mock.quarterly_cashflow = pd.DataFrame()
    mock.info = {}
    return mock


def test_failed_ticker_still_gets_attempt_stamped(tmp_db):
    """
    Regression: a ticker that fails every time must still have
    fundamentals_attempted_at stamped, otherwise it stays at the front of the
    never-attempted queue forever and permanently stalls the nightly rotation.
    """
    import data.financial_ingestion as mod
    _seed_security(tmp_db, "DELISTED")

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _empty_income_ticker()
        result = mod.refresh(["DELISTED"])

    assert result["failed"] == ["DELISTED"]
    assert result["updated"] == 0
    row = connection.fetchone(
        "SELECT fundamentals_attempted_at FROM securities WHERE ticker='DELISTED'",
        db_path=tmp_db,
    )
    assert row["fundamentals_attempted_at"] == date.today().isoformat()


def test_stale_gate_skips_recently_attempted_ticker(tmp_db):
    import data.financial_ingestion as mod
    _seed_security(tmp_db, "MSFT")
    connection.execute(
        "UPDATE securities SET fundamentals_attempted_at=? WHERE ticker='MSFT'",
        (date.today().isoformat(),), db_path=tmp_db,
    )

    with patch.object(mod, "yf") as mock_yf:
        result = mod.refresh(["MSFT"])

    mock_yf.Ticker.assert_not_called()
    assert result["skipped"] == 1


def test_stale_attempt_is_retried(tmp_db):
    """An attempt older than _STALE_DAYS must not be skipped."""
    import data.financial_ingestion as mod
    _seed_security(tmp_db, "OLD")
    connection.execute(
        "UPDATE securities SET fundamentals_attempted_at='2020-01-01' WHERE ticker='OLD'",
        db_path=tmp_db,
    )

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _empty_income_ticker()
        result = mod.refresh(["OLD"])

    mock_yf.Ticker.assert_called_once_with("OLD")
    assert result["skipped"] == 0
    row = connection.fetchone(
        "SELECT fundamentals_attempted_at FROM securities WHERE ticker='OLD'",
        db_path=tmp_db,
    )
    assert row["fundamentals_attempted_at"] == date.today().isoformat()
