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


def _seed_mutual_fund(tmp_db, ticker, fund_category_date=None):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at, fund_category_date)
           VALUES (?, ?, 'mutual_fund', 1, '2026-01-01', '2026-01-01', ?)""",
        (ticker, ticker, fund_category_date),
        db_path=tmp_db,
    )


def _write_mutual_fund_csv(tmp_path, rows: list[dict]) -> None:
    import csv as csv_module
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    fieldnames = [
        "Ticker", "Fund Name", "Fund Category", "Gross Expense Ratio",
        "Morningstar Overall Rating", "In Fidelity", "In Schwab", "In E*TRADE",
        "Entity Name", "CIK Number", "SEC Match Status",
    ]
    with open(config_dir / "mutual_fund_data.csv", "w", newline="") as f:
        writer = csv_module.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({**dict.fromkeys(fieldnames, ""), **row})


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


# ── mutual_fund_data.csv enrichment ─────────────────────────────────────────

def test_csv_overrides_category_and_family_when_yfinance_lacks_them(tmp_db, tmp_path):
    """
    yfinance reliably returns aum for mutual funds but not category/fund_family —
    the CSV should fill in exactly those fields without discarding yfinance's aum.
    """
    import data.etf_info_ingestion as mod
    _seed_mutual_fund(tmp_db, "VTSAX")
    _write_mutual_fund_csv(tmp_path, [{
        "Ticker": "VTSAX", "Fund Category": "Large Blend",
        "Gross Expense Ratio": "0.04%", "Morningstar Overall Rating": "4 Stars",
        "Entity Name": "VANGUARD",
    }])

    fake_info = {"totalAssets": 1.0e12, "category": None, "fundFamily": None}
    with patch.object(mod, "yf") as mock_yf, \
         patch.object(config, "DB_PATH", tmp_db), \
         patch.object(config, "BASE_DIR", tmp_path):
        mock_yf.Ticker.return_value = _fake_ticker(fake_info)
        result = mod.refresh_etf_info()

    assert result["enriched"] == 1
    row = connection.fetchone("SELECT * FROM securities WHERE ticker='VTSAX'", db_path=tmp_db)
    assert row["fund_category"] == "Large Blend"
    assert row["fund_family"] == "VANGUARD"
    assert row["expense_ratio"] == pytest.approx(0.0004)
    assert row["ms_rating"] == 4
    assert row["aum"] == 1.0e12  # preserved from yfinance, not overwritten by the CSV


def test_csv_alone_is_enough_when_yfinance_soft_fails(tmp_db, tmp_path):
    """A mutual fund with no yfinance data at all still gets enriched from the CSV."""
    import data.etf_info_ingestion as mod
    _seed_mutual_fund(tmp_db, "VIGAX")
    _write_mutual_fund_csv(tmp_path, [{
        "Ticker": "VIGAX", "Fund Category": "Large Growth",
        "Gross Expense Ratio": "0.05%", "Morningstar Overall Rating": "3 Stars",
        "Entity Name": "VANGUARD",
    }])

    with patch.object(mod, "yf") as mock_yf, \
         patch.object(config, "DB_PATH", tmp_db), \
         patch.object(config, "BASE_DIR", tmp_path):
        mock_yf.Ticker.return_value = _fake_ticker({})  # soft failure, data=None
        result = mod.refresh_etf_info()

    assert result["enriched"] == 1
    assert result["skipped"] == 0
    row = connection.fetchone("SELECT * FROM securities WHERE ticker='VIGAX'", db_path=tmp_db)
    assert row["fund_category"] == "Large Growth"
    assert row["ms_rating"] == 3


def test_ticker_not_in_csv_falls_back_to_yfinance_only(tmp_db, tmp_path):
    """A mutual fund ticker absent from the CSV behaves exactly as before (no CSV file needed)."""
    import data.etf_info_ingestion as mod
    _seed_mutual_fund(tmp_db, "FSKAX")
    _write_mutual_fund_csv(tmp_path, [{"Ticker": "SOMEOTHERFUND", "Fund Category": "Bond"}])

    fake_info = {"totalAssets": 5.0e10, "category": "Total Market", "fundFamily": "Fidelity"}
    with patch.object(mod, "yf") as mock_yf, \
         patch.object(config, "DB_PATH", tmp_db), \
         patch.object(config, "BASE_DIR", tmp_path):
        mock_yf.Ticker.return_value = _fake_ticker(fake_info)
        result = mod.refresh_etf_info()

    assert result["enriched"] == 1
    row = connection.fetchone("SELECT * FROM securities WHERE ticker='FSKAX'", db_path=tmp_db)
    assert row["fund_category"] == "Total Market"
    assert row["fund_family"] == "Fidelity"


def test_etf_security_type_ignores_csv(tmp_db, tmp_path):
    """CSV enrichment only applies to security_type='mutual_fund', never 'etf'."""
    import data.etf_info_ingestion as mod
    _seed_etf(tmp_db, "VTSAX")  # same ticker as a mutual fund, but tagged 'etf' here
    _write_mutual_fund_csv(tmp_path, [{"Ticker": "VTSAX", "Fund Category": "Large Blend"}])

    fake_info = {"totalAssets": 1.0e9, "category": "Technology", "fundFamily": "State Street"}
    with patch.object(mod, "yf") as mock_yf, \
         patch.object(config, "DB_PATH", tmp_db), \
         patch.object(config, "BASE_DIR", tmp_path):
        mock_yf.Ticker.return_value = _fake_ticker(fake_info)
        result = mod.refresh_etf_info()

    assert result["enriched"] == 1
    row = connection.fetchone("SELECT fund_category FROM securities WHERE ticker='VTSAX'", db_path=tmp_db)
    assert row["fund_category"] == "Technology"  # yfinance's value, not the CSV's
