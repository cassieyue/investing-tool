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


def test_update_valuation_ratios_persists_ttm_ratios(tmp_db):
    from data.financial_ingestion import _update_valuation_ratios

    _seed_for_valuation(tmp_db, "AAPL", adj_close=200.0, revenue=4e11,
                         ebitda=1.3e11, eps_diluted=6.5, fcf=1e11)

    _update_valuation_ratios("AAPL", {"sharesOutstanding": 15_000_000_000})

    row = connection.fetchone(
        """SELECT pe_ttm, ev_ebitda_ttm, ev_revenue_ttm, p_fcf_ttm
           FROM financials WHERE ticker='AAPL' AND period_type='ttm'""",
        db_path=tmp_db,
    )
    assert row["pe_ttm"] == pytest.approx(200.0 / 6.5)
    assert row["p_fcf_ttm"] is not None


def test_update_valuation_ratios_does_not_write_market_cap(tmp_db):
    """market_cap/market_cap_band are solely _update_info_derived_fields()'s responsibility now."""
    from data.financial_ingestion import _update_valuation_ratios

    _seed_for_valuation(tmp_db, "AAPL", adj_close=200.0, revenue=4e11,
                         ebitda=1.3e11, eps_diluted=6.5, fcf=1e11)

    _update_valuation_ratios("AAPL", {"sharesOutstanding": 15_000_000_000})

    row = connection.fetchone(
        "SELECT market_cap, market_cap_band FROM securities WHERE ticker='AAPL'",
        db_path=tmp_db,
    )
    assert row["market_cap"] is None
    assert row["market_cap_band"] is None


# ─────────────────────────────────────────────────────────────────────────────
# _update_info_derived_fields()
# ─────────────────────────────────────────────────────────────────────────────

def _seed_equity_for_info(tmp_db, ticker, sector="", industry="",
                           market_cap=None, market_cap_band=None, description=None):
    connection.execute(
        """INSERT INTO securities
           (ticker, name, security_type, active, created_at, updated_at,
            sector, industry, market_cap, market_cap_band, description)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01', ?, ?, ?, ?, ?)""",
        (ticker, ticker, sector, industry, market_cap, market_cap_band, description),
        db_path=tmp_db,
    )


def test_update_info_derived_fields_writes_sector_market_cap_description(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {
        "sector": "Technology", "industry": "Semiconductors",
        "marketCap": 5_000_000_000, "longBusinessSummary": "Makes chips.",
    })

    row = connection.fetchone(
        """SELECT sector, industry, market_cap, market_cap_band, description
           FROM securities WHERE ticker='NEWCO'""",
        db_path=tmp_db,
    )
    assert row["sector"] == "Technology"
    assert row["industry"] == "Semiconductors"
    assert row["market_cap"] == pytest.approx(5_000_000_000)
    assert row["market_cap_band"] == "mid"
    assert row["description"] == "Makes chips."


def test_update_info_derived_fields_does_not_overwrite_existing_sector_with_blank(tmp_db):
    """Coalescing: a blank sector/industry from .info must not wipe existing good data."""
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "AAPL", sector="Technology", industry="Consumer Electronics")

    _update_info_derived_fields("AAPL", {"sector": "", "industry": ""})

    row = connection.fetchone(
        "SELECT sector, industry FROM securities WHERE ticker='AAPL'", db_path=tmp_db,
    )
    assert row["sector"] == "Technology"
    assert row["industry"] == "Consumer Electronics"


def test_update_info_derived_fields_leaves_market_cap_untouched_on_transient_miss(tmp_db):
    """A transient info miss (empty info dict) must not null out a previously-good value."""
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "AAPL", market_cap=3e12, market_cap_band="mega")

    _update_info_derived_fields("AAPL", {})

    row = connection.fetchone(
        "SELECT market_cap, market_cap_band FROM securities WHERE ticker='AAPL'", db_path=tmp_db,
    )
    assert row["market_cap"] == pytest.approx(3e12)
    assert row["market_cap_band"] == "mega"


def test_update_info_derived_fields_upserts_earnings_calendar(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NVDA")

    _update_info_derived_fields("NVDA", {"earningsTimestampStart": 1787774400})  # 2026-08-26 UTC

    row = connection.fetchone(
        "SELECT next_earnings_date, source FROM earnings_calendar WHERE ticker='NVDA'",
        db_path=tmp_db,
    )
    assert row["next_earnings_date"] == "2026-08-26"
    assert row["source"] == "yfinance"


def test_update_info_derived_fields_skips_earnings_calendar_when_missing(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {"sector": "Technology"})

    row = connection.fetchone(
        "SELECT * FROM earnings_calendar WHERE ticker='NEWCO'", db_path=tmp_db,
    )
    assert row is None


def test_update_info_derived_fields_writes_country_currency_beta_shares(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {
        "country": "United States", "currency": "USD",
        "beta": 1.24, "sharesOutstanding": 15_000_000_000,
    })

    row = connection.fetchone(
        "SELECT country, currency, beta, shares_outstanding FROM securities WHERE ticker='NEWCO'",
        db_path=tmp_db,
    )
    assert row["country"] == "United States"
    assert row["currency"] == "USD"
    assert row["beta"] == pytest.approx(1.24)
    assert row["shares_outstanding"] == pytest.approx(15_000_000_000)


def test_update_info_derived_fields_writes_beta_zero(tmp_db):
    """beta=0.0 is a valid value and must be written, not treated as missing."""
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {"beta": 0.0})

    row = connection.fetchone("SELECT beta FROM securities WHERE ticker='NEWCO'", db_path=tmp_db)
    assert row["beta"] == pytest.approx(0.0)


def test_update_info_derived_fields_does_not_overwrite_country_currency_on_transient_miss(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")
    connection.execute(
        "UPDATE securities SET country='Canada', currency='CAD' WHERE ticker='NEWCO'", db_path=tmp_db,
    )

    _update_info_derived_fields("NEWCO", {})

    row = connection.fetchone(
        "SELECT country, currency FROM securities WHERE ticker='NEWCO'", db_path=tmp_db,
    )
    assert row["country"] == "Canada"
    assert row["currency"] == "CAD"


def test_update_info_derived_fields_writes_dividend_rate(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {"dividendRate": 1.08})

    row = connection.fetchone("SELECT dividend_rate FROM securities WHERE ticker='NEWCO'", db_path=tmp_db)
    assert row["dividend_rate"] == pytest.approx(1.08)


def test_update_info_derived_fields_writes_listed_date_from_milliseconds(tmp_db):
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {"firstTradeDateMilliseconds": 1787774400000})  # 2026-08-26 UTC

    row = connection.fetchone("SELECT listed_date FROM securities WHERE ticker='NEWCO'", db_path=tmp_db)
    assert row["listed_date"] == "2026-08-26"


def test_update_info_derived_fields_skips_profile_fields_when_info_empty(tmp_db):
    """An empty info dict must leave all new profile columns untouched (None), not error."""
    from data.financial_ingestion import _update_info_derived_fields
    _seed_equity_for_info(tmp_db, "NEWCO")

    _update_info_derived_fields("NEWCO", {})

    row = connection.fetchone(
        "SELECT country, currency, beta, shares_outstanding, listed_date FROM securities WHERE ticker='NEWCO'",
        db_path=tmp_db,
    )
    assert row["country"] is None
    assert row["currency"] is None
    assert row["beta"] is None
    assert row["shares_outstanding"] is None
    assert row["listed_date"] is None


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


def test_refresh_one_populates_info_fields_even_when_income_data_is_empty(tmp_db):
    """
    A ticker with zero quarterly income data (e.g. thin coverage, delisted)
    must still get sector/market_cap populated from .info before refresh()
    fails it for missing income data — these fields don't need TTM/income
    data at all, so they shouldn't be blocked by a ticker that lacks it.
    """
    import data.financial_ingestion as mod
    _seed_security(tmp_db, "THIN")

    mock_ticker = MagicMock()
    mock_ticker.quarterly_income_stmt = pd.DataFrame()
    mock_ticker.quarterly_financials = pd.DataFrame()
    mock_ticker.quarterly_balance_sheet = pd.DataFrame()
    mock_ticker.quarterly_cashflow = pd.DataFrame()
    mock_ticker.info = {"sector": "Energy", "marketCap": 296_601_984}

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = mock_ticker
        result = mod.refresh(["THIN"])

    assert result["failed"] == ["THIN"]  # still fails overall — no income data
    row = connection.fetchone(
        "SELECT sector, market_cap FROM securities WHERE ticker='THIN'", db_path=tmp_db,
    )
    assert row["sector"] == "Energy"
    assert row["market_cap"] == pytest.approx(296_601_984)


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
