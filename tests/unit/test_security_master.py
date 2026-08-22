"""
Unit tests for data/security_master.py.
All HTTP calls are mocked — no network access.
"""
import json
import textwrap
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from db import connection
import config


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    # Patch config.DB_PATH so all connection calls use the temp DB
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


# ── load_sp500 ────────────────────────────────────────────────────────────────

def test_load_sp500_normalises_dot_to_dash(tmp_db):
    """BRK.B from FMP must become BRK-B."""
    fake_response = [
        {"symbol": "BRK.B", "name": "Berkshire Hathaway", "sector": "Financials",
         "subSector": "Insurance", "exchangeShortName": "NYSE"},
        {"symbol": "AAPL", "name": "Apple Inc.", "sector": "Technology",
         "subSector": "Hardware", "exchangeShortName": "NASDAQ"},
    ]
    mock_resp = MagicMock()
    mock_resp.json.return_value = fake_response
    mock_resp.raise_for_status = MagicMock()

    with patch("data.security_master.requests.get", return_value=mock_resp), \
         patch.object(config, "FMP_API_KEY", "test_key"):
        from data import security_master
        rows = security_master.load_sp500()

    tickers = [r["ticker"] for r in rows]
    assert "BRK-B" in tickers
    assert "BRK.B" not in tickers


def test_load_sp500_falls_back_on_empty_fmp(tmp_db):
    """Empty FMP response → Wikipedia fallback is attempted."""
    import data.security_master as sm

    mock_resp = MagicMock()
    mock_resp.json.return_value = []  # empty list triggers fallback
    mock_resp.raise_for_status = MagicMock()

    fake_wiki = [
        {"ticker": "AAPL", "name": "Apple Inc.", "exchange": "NASDAQ",
         "sector": "Technology", "industry": "Hardware"}
    ]
    # Patch both the HTTP call and the Wikipedia helper — no module reload needed
    with patch.object(sm, "requests") as mock_requests, \
         patch.object(config, "FMP_API_KEY", "test_key"), \
         patch.object(sm, "_load_sp500_wikipedia", return_value=fake_wiki):
        mock_requests.get.return_value = mock_resp
        rows = sm.load_sp500()

    assert len(rows) >= 1


# ── refresh ───────────────────────────────────────────────────────────────────

def _mock_fmp_constituents(tickers_and_sectors: list[tuple]) -> list[dict]:
    return [
        {"symbol": t, "name": t, "sector": s, "subSector": s,
         "exchangeShortName": "NASDAQ"}
        for t, s in tickers_and_sectors
    ]


def test_refresh_adds_new_securities(tmp_db):
    fake_data = _mock_fmp_constituents([("AAPL", "Technology"), ("MSFT", "Technology")])
    mock_resp = MagicMock()
    mock_resp.json.return_value = fake_data
    mock_resp.raise_for_status = MagicMock()

    with patch("data.security_master.requests.get", return_value=mock_resp), \
         patch.object(config, "FMP_API_KEY", "test_key"):
        import importlib
        import data.security_master as sm
        importlib.reload(sm)
        result = sm.refresh("sp500")

    assert result["added"] == 2
    assert result["removed"] == 0

    rows = connection.fetchall(
        "SELECT ticker FROM securities WHERE active=1 AND security_type='equity'",
        db_path=tmp_db,
    )
    tickers = {r["ticker"] for r in rows}
    assert {"AAPL", "MSFT"}.issubset(tickers)


def test_refresh_marks_removed_as_inactive(tmp_db):
    """Ticker present in first refresh but absent in second → active=0."""
    # First refresh: AAPL + MSFT
    initial_data = _mock_fmp_constituents([("AAPL", "Tech"), ("MSFT", "Tech")])
    mock_resp = MagicMock()
    mock_resp.json.return_value = initial_data
    mock_resp.raise_for_status = MagicMock()

    with patch("data.security_master.requests.get", return_value=mock_resp), \
         patch.object(config, "FMP_API_KEY", "test_key"):
        import importlib
        import data.security_master as sm
        importlib.reload(sm)
        sm.refresh("sp500")

    # Second refresh: MSFT only (AAPL removed)
    updated_data = _mock_fmp_constituents([("MSFT", "Tech")])
    mock_resp.json.return_value = updated_data

    with patch("data.security_master.requests.get", return_value=mock_resp), \
         patch.object(config, "FMP_API_KEY", "test_key"):
        importlib.reload(sm)
        result = sm.refresh("sp500")

    assert result["removed"] == 1
    row = connection.fetchone(
        "SELECT active FROM securities WHERE ticker='AAPL'", db_path=tmp_db
    )
    assert row["active"] == 0


# ── get_active_tickers ─────────────────────────────────────────────────────────

def test_get_active_tickers_filters_by_universe(tmp_db):
    """get_active_tickers only returns tickers tagged with the requested universe."""
    fake_data = _mock_fmp_constituents([("AAPL", "Tech"), ("NVDA", "Tech")])
    mock_resp = MagicMock()
    mock_resp.json.return_value = fake_data
    mock_resp.raise_for_status = MagicMock()

    with patch("data.security_master.requests.get", return_value=mock_resp), \
         patch.object(config, "FMP_API_KEY", "test_key"):
        import importlib
        import data.security_master as sm
        importlib.reload(sm)
        sm.refresh("sp500")
        tickers = sm.get_active_tickers("sp500")

    # Should contain AAPL + NVDA (and sector ETFs from config)
    assert "AAPL" in tickers
    assert "NVDA" in tickers


def test_get_active_tickers_excludes_inactive(tmp_db):
    """Inactive tickers are never returned."""
    # Insert directly and mark as inactive
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('DEAD', 'Dead Co', 'equity', 0, '2026-01-01', '2026-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) "
        "VALUES ('DEAD', 'sp500', '2026-01-01')",
        db_path=tmp_db,
    )

    with patch.object(config, "FMP_API_KEY", ""):
        import importlib
        import data.security_master as sm
        importlib.reload(sm)
        tickers = sm.get_active_tickers("sp500")

    assert "DEAD" not in tickers


# ── iShares CSV loader ─────────────────────────────────────────────────────────

# Minimal iShares-format CSV: 3 metadata rows, then header, then data + non-equity rows.
# Kept small (5 columns) so column alignment is unambiguous across all parsers.
_FAKE_ISHARES_CSV = textwrap.dedent("""\
    iShares Russell 1000 ETF
    As Of,2026-06-25

    Name,Ticker,Asset Class,Sector,Exchange
    APPLE INC,AAPL,Equity,Information Technology,NASDAQ
    MICROSOFT CORP,MSFT,Equity,Information Technology,NASDAQ
    JPMORGAN CHASE,JPM,Equity,Financials,NYSE
    Cash and/or Derivatives,,Cash,,
""")


def _mock_ishares_response(csv_text: str) -> MagicMock:
    mock = MagicMock()
    mock.text = csv_text
    mock.raise_for_status = MagicMock()
    return mock


def test_load_russell1000_parses_equity_rows(tmp_db):
    """load_russell1000 returns only equity rows from the iShares CSV."""
    import data.security_master as sm
    with patch.object(sm, "requests") as mock_req:
        mock_req.get.return_value = _mock_ishares_response(_FAKE_ISHARES_CSV)
        rows = sm.load_russell1000()

    tickers = [r["ticker"] for r in rows]
    assert "AAPL" in tickers
    assert "MSFT" in tickers
    assert "JPM" in tickers
    # Cash row should be excluded
    assert "" not in tickers
    assert len(rows) == 3


def test_load_russell3000_uses_iwv_url(tmp_db):
    """load_russell3000 fetches from the IWV portfolioId, not IWB's."""
    import data.security_master as sm
    with patch.object(sm, "requests") as mock_req:
        mock_req.get.return_value = _mock_ishares_response(_FAKE_ISHARES_CSV)
        sm.load_russell3000()
        called_url = mock_req.get.call_args[0][0]

    assert called_url == sm._ISHARES_URLS["IWV"]
    assert called_url != sm._ISHARES_URLS["IWB"]


def test_ishares_normalises_information_technology_sector(tmp_db):
    """'Information Technology' from iShares maps to 'Technology' (matches config.SECTOR_ETFS)."""
    import data.security_master as sm
    with patch.object(sm, "requests") as mock_req:
        mock_req.get.return_value = _mock_ishares_response(_FAKE_ISHARES_CSV)
        rows = sm.load_russell1000()

    aapl = next(r for r in rows if r["ticker"] == "AAPL")
    assert aapl["sector"] == "Technology"


def test_ishares_normalises_dot_tickers():
    """Tickers with dots are normalised to dashes (BRK.B → BRK-B)."""
    from data.security_master import _norm_ticker
    assert _norm_ticker("BRK.B") == "BRK-B"
    assert _norm_ticker("-") == ""
    assert _norm_ticker("nan") == ""
    assert _norm_ticker("  AAPL  ") == "AAPL"


def test_norm_ticker_converts_preferred_stock_dollar_notation():
    """
    NASDAQ Trader's TICKER$SERIES (or bare TICKER$) preferred-stock notation
    must convert to yfinance's TICKER-PSERIES form — found during the Phase 0.5
    price backfill, where 374 tickers failed under the unconverted $ form.
    """
    from data.security_master import _norm_ticker
    assert _norm_ticker("BAC$L") == "BAC-PL"
    assert _norm_ticker("ATH$A") == "ATH-PA"
    assert _norm_ticker("TY$") == "TY-P"
    # Not a preferred-stock pattern — must not be mangled by the regex
    assert _norm_ticker("AAPL") == "AAPL"


# ── cross-universe removal fix ─────────────────────────────────────────────────

def test_removal_does_not_deactivate_tickers_in_other_universes(tmp_db):
    """
    A ticker removed from sp500 but still tagged as russell1000
    must NOT be set active=0.
    """
    import importlib
    import data.security_master as sm

    # Seed: AAPL in both sp500 and russell1000
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('AAPL', 'Apple', 'equity', 1, '2026-01-01', '2026-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('AAPL','sp500','2026-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('AAPL','russell1000','2026-01-01')",
        db_path=tmp_db,
    )

    # Refresh sp500 with AAPL absent → removal detected
    mock_resp = MagicMock()
    mock_resp.json.return_value = [
        {"symbol": "MSFT", "name": "Microsoft", "sector": "Technology",
         "subSector": "Software", "exchangeShortName": "NASDAQ"},
    ]
    mock_resp.raise_for_status = MagicMock()

    # Use string-form patch so the target survives without a module reload
    with patch("data.security_master.requests.get", return_value=mock_resp), \
         patch.object(config, "FMP_API_KEY", "test_key"):
        result = sm.refresh("sp500")

    assert result["removed"] == 1
    row = connection.fetchone(
        "SELECT active FROM securities WHERE ticker='AAPL'", db_path=tmp_db
    )
    # AAPL is still in russell1000 → must stay active
    assert row["active"] == 1


def test_removal_deactivates_ticker_with_no_other_universes(tmp_db):
    """A ticker removed from its only universe IS set active=0."""
    import importlib
    import data.security_master as sm

    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('GONE', 'Gone Co', 'equity', 1, '2026-01-01', '2026-01-01')",
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('GONE','sp500','2026-01-01')",
        db_path=tmp_db,
    )

    # Refresh sp500 with GONE absent
    mock_resp = MagicMock()
    mock_resp.json.return_value = [
        {"symbol": "MSFT", "name": "Microsoft", "sector": "Technology",
         "subSector": "Software", "exchangeShortName": "NASDAQ"},
    ]
    mock_resp.raise_for_status = MagicMock()

    with patch.object(sm, "requests") as mock_req, \
         patch.object(config, "FMP_API_KEY", "test_key"):
        mock_req.get.return_value = mock_resp
        importlib.reload(sm)
        sm.refresh("sp500")

    row = connection.fetchone(
        "SELECT active FROM securities WHERE ticker='GONE'", db_path=tmp_db
    )
    assert row["active"] == 0


def test_refresh_raises_on_unknown_universe(tmp_db):
    """Passing an unknown universe string raises ValueError."""
    import data.security_master as sm
    with pytest.raises(ValueError, match="Unknown universe"):
        sm.refresh("nasdaq100")


# ── NASDAQ Trader full-market loader ───────────────────────────────────────────

# Pipe-delimited, matches real nasdaqlisted.txt/otherlisted.txt shape (footer row stripped by caller).
_FAKE_NASDAQ_LISTED = (
    "Symbol|Security Name|Market Category|Test Issue|Financial Status|ETF|Round Lot Size\n"
    "AAPL|Apple Inc. - Common Stock|Q|N|N|N|100\n"
    "QQQ|Invesco QQQ Trust|Q|N|N|Y|100\n"
    "AAPLW|Apple Inc. - Warrant|Q|N|N|N|100\n"
    "TESTZ|Test Issue Co|Q|Y|N|N|100\n"
    "0000001|Record Count\n"
)
_FAKE_OTHER_LISTED = (
    "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\n"
    "BRK-B|Berkshire Hathaway Inc.|N|BRK-B|N|100|N|BRK-B\n"
    "SPY|SPDR S&P 500 ETF Trust|P|SPY|Y|100|N|SPY\n"
    "0000001|Record Count\n"
)


def _mock_nasdaq_trader_responses():
    def _get(url, **kwargs):
        mock = MagicMock()
        mock.raise_for_status = MagicMock()
        mock.text = _FAKE_NASDAQ_LISTED if "nasdaqlisted" in url else _FAKE_OTHER_LISTED
        return mock
    return _get


def test_load_all_us_equity_excludes_warrants_and_test_issues():
    import data.security_master as sm
    with patch.object(sm, "requests") as mock_req:
        mock_req.get.side_effect = _mock_nasdaq_trader_responses()
        rows = sm.load_all_us_equity()

    tickers = {r["ticker"] for r in rows}
    assert "AAPL" in tickers
    assert "BRK-B" in tickers
    assert "AAPLW" not in tickers   # warrant suffix
    assert "TESTZ" not in tickers   # Test Issue == Y
    assert all(r["security_type"] == "equity" for r in rows)


def test_load_all_us_etfs_returns_only_etf_flagged_rows():
    import data.security_master as sm
    with patch.object(sm, "requests") as mock_req:
        mock_req.get.side_effect = _mock_nasdaq_trader_responses()
        rows = sm.load_all_us_etfs()

    tickers = {r["ticker"] for r in rows}
    assert tickers == {"QQQ", "SPY"}
    assert all(r["security_type"] == "etf" for r in rows)


def test_nasdaq_trader_dedupes_ticker_across_both_files():
    """A ticker present in both files (shouldn't normally happen) keeps one row."""
    import data.security_master as sm
    with patch.object(sm, "requests") as mock_req:
        mock_req.get.side_effect = _mock_nasdaq_trader_responses()
        rows = sm._load_nasdaq_trader_universe()

    tickers = [r["ticker"] for r in rows]
    assert len(tickers) == len(set(tickers))


def test_refresh_all_us_etf_sets_etf_security_type(tmp_db):
    """refresh() must honor each loader's security_type, not hardcode 'equity'."""
    import data.security_master as sm
    with patch.object(sm, "requests") as mock_req:
        mock_req.get.side_effect = _mock_nasdaq_trader_responses()
        sm.refresh("all_us_etf")

    row = connection.fetchone("SELECT security_type FROM securities WHERE ticker='QQQ'", db_path=tmp_db)
    assert row["security_type"] == "etf"


def test_refresh_does_not_blank_existing_sector(tmp_db):
    """
    A universe whose loader returns sector="" (e.g. all_us_equity, sourced from
    NASDAQ Trader) must NOT overwrite a real sector value already written by a
    richer source (e.g. sp500, sourced from Wikipedia's GICS table).
    Replays the bug found 2026-08-20: AAPL/MSFT/JPM/XOM had sector/industry
    wiped because all_us_equity's refresh ran after sp500's in the same
    monthly.py loop.
    """
    import data.security_master as sm

    # Seed AAPL with a real sector/industry, as if sp500's refresh already ran.
    connection.execute(
        """INSERT INTO securities
           (ticker, name, exchange, sector, industry, security_type, active, created_at, updated_at)
           VALUES ('AAPL', 'Apple Inc.', 'NASDAQ', 'Technology', 'Technology Hardware', 'equity', 1, '2026-01-01', '2026-01-01')""",
        db_path=tmp_db,
    )

    # all_us_equity's loader always returns sector="", industry="" (NASDAQ Trader
    # has no GICS data) — mock requests so refresh("all_us_equity") sees AAPL.
    fake_listed = (
        "Symbol|Security Name|Market Category|Test Issue|Financial Status|ETF|Round Lot Size\n"
        "AAPL|Apple Inc. - Common Stock|Q|N|N|N|100\n"
        "0000001|Record Count\n"
    )
    fake_other = (
        "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\n"
        "0000001|Record Count\n"
    )

    def _get(url, **kwargs):
        mock = MagicMock()
        mock.raise_for_status = MagicMock()
        mock.text = fake_listed if "nasdaqlisted" in url else fake_other
        return mock

    with patch.object(sm, "requests") as mock_req:
        mock_req.get.side_effect = _get
        sm.refresh("all_us_equity")

    row = connection.fetchone(
        "SELECT sector, industry FROM securities WHERE ticker='AAPL'", db_path=tmp_db
    )
    assert row["sector"] == "Technology"
    assert row["industry"] == "Technology Hardware"


# ── mutual fund list loader ─────────────────────────────────────────────────────

def test_load_mutual_funds_skips_comments_and_blanks(tmp_path):
    import data.security_master as sm
    fake_config_dir = tmp_path / "config"
    fake_config_dir.mkdir()
    (fake_config_dir / "mutual_funds.txt").write_text(
        "# comment\nVTSAX\n\nVIGAX\n# another comment\nVEMAX\n"
    )
    with patch.object(config, "BASE_DIR", tmp_path):
        rows = sm.load_mutual_funds()

    tickers = [r["ticker"] for r in rows]
    assert tickers == ["VTSAX", "VIGAX", "VEMAX"]
    assert all(r["security_type"] == "mutual_fund" for r in rows)


def test_load_mutual_funds_missing_file_returns_empty(tmp_path):
    import data.security_master as sm
    with patch.object(config, "BASE_DIR", tmp_path):
        rows = sm.load_mutual_funds()
    assert rows == []


# ── global indices loader ───────────────────────────────────────────────────

def test_load_global_indices_parses_yaml(tmp_path):
    import data.security_master as sm
    fake_config_dir = tmp_path / "config"
    fake_config_dir.mkdir()
    (fake_config_dir / "global_indices.yaml").write_text(
        "indices:\n"
        "  - ticker: \"^GSPC\"\n"
        "    name: \"S&P 500\"\n"
        "    region: Americas\n"
        "  - ticker: \"^FTSE\"\n"
        "    name: \"FTSE 100\"\n"
        "    region: Europe\n"
    )
    with patch.object(config, "BASE_DIR", tmp_path):
        rows = sm.load_global_indices()

    assert len(rows) == 2
    gspc = next(r for r in rows if r["ticker"] == "^GSPC")
    assert gspc["name"] == "S&P 500"
    assert gspc["exchange"] == "Americas"
    assert gspc["security_type"] == "etf"
    ftse = next(r for r in rows if r["ticker"] == "^FTSE")
    assert ftse["exchange"] == "Europe"


def test_load_global_indices_missing_file_returns_empty(tmp_path):
    import data.security_master as sm
    with patch.object(config, "BASE_DIR", tmp_path):
        rows = sm.load_global_indices()
    assert rows == []


def test_global_index_registered_in_universe_loaders():
    import data.security_master as sm
    assert "global_index" in sm._UNIVERSE_LOADERS
    assert sm._UNIVERSE_LOADERS["global_index"] is sm.load_global_indices
