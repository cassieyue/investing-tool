"""
Unit tests for data/security_master.py.
All FMP HTTP calls are mocked — no network access.
"""
import json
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
