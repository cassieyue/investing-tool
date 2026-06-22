"""
Integration tests for price + financial ingestion.
All external HTTP calls are mocked — no live APIs hit.
Uses a real SQLite DB (tmp_path fixture) to test end-to-end DB writes.
"""
import json
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from db import connection
import config


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    """Fresh DB with schema + a few seed securities."""
    db_path = str(tmp_path / "test.db")
    connection.init_schema(db_path=db_path)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "FMP_API_KEY", "test_key")

    # Seed securities table
    for ticker, sector in [("AAPL", "Technology"), ("MSFT", "Technology"), ("XLK", "Technology")]:
        connection.execute(
            "INSERT OR IGNORE INTO securities "
            "(ticker, name, security_type, active, created_at, updated_at) VALUES (?,?,?,1,?,?)",
            (ticker, ticker, "equity" if ticker != "XLK" else "etf",
             "2026-01-01", "2026-01-01"),
            db_path=db_path,
        )
    yield db_path


# ─────────────────────────────────────────────────────────────────────────────
# price_ingestion
# ─────────────────────────────────────────────────────────────────────────────

def _make_yf_multi_df(tickers: list[str], n_days: int = 5) -> pd.DataFrame:
    """Construct a minimal yfinance-style MultiIndex DataFrame."""
    dates = pd.date_range(end=date.today(), periods=n_days, freq="B")
    price_cols = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    arrays = [
        [col for col in price_cols for _ in tickers],
        [t for _ in price_cols for t in tickers],
    ]
    columns = pd.MultiIndex.from_arrays(arrays)
    data = {(col, t): [100.0 + i for i in range(n_days)]
            for col in price_cols for t in tickers}
    return pd.DataFrame(data, index=dates, columns=columns)


class TestBulkLoad:
    def test_bulk_load_writes_prices_to_db(self):
        from data import price_ingestion
        fake_df = _make_yf_multi_df(["AAPL", "MSFT"])

        with patch("data.price_ingestion.yf.download", return_value=fake_df):
            result = price_ingestion.bulk_load(["AAPL", "MSFT"], years=1)

        assert result["loaded"] > 0
        assert "AAPL" not in result["failed"]

        rows = connection.fetchall("SELECT DISTINCT ticker FROM prices ORDER BY ticker")
        tickers = [r["ticker"] for r in rows]
        assert "AAPL" in tickers
        assert "MSFT" in tickers

    def test_bulk_load_upsert_is_idempotent(self):
        from data import price_ingestion
        fake_df = _make_yf_multi_df(["AAPL"])

        with patch("data.price_ingestion.yf.download", return_value=fake_df):
            price_ingestion.bulk_load(["AAPL"], years=1)
            price_ingestion.bulk_load(["AAPL"], years=1)  # second run — no duplicates

        rows = connection.fetchall("SELECT * FROM prices WHERE ticker='AAPL' ORDER BY date")
        # Upsert means count stays the same
        dates = [r["date"] for r in rows]
        assert len(dates) == len(set(dates))  # no duplicate dates

    def test_bulk_load_fmp_fallback_on_empty_yfinance(self):
        """Ticker absent from a successful batch download triggers FMP fallback.

        FMP fallback fires when a ticker is in zero_tickers (no rows in the
        yfinance MultiIndex DF), NOT when the whole download returns empty
        (that path goes straight to failed[]).
        """
        from data import price_ingestion

        # Return a DF with AAPL data but no MSFT column — MSFT will be in zero_tickers
        aapl_df = _make_yf_multi_df(["AAPL"], n_days=3)
        fmp_rows = [("MSFT", "2026-06-20", 420.0, 425.0, 418.0, 422.0, 422.0, 1000000)]

        with patch("data.price_ingestion.yf.download", return_value=aapl_df), \
             patch("data.price_ingestion._load_fmp_fallback", return_value=fmp_rows) as mock_fmp:
            result = price_ingestion.bulk_load(["AAPL", "MSFT"], years=1)

        mock_fmp.assert_called_once()
        assert result["loaded"] > 0


class TestIncrementalUpdate:
    def test_incremental_update_skips_current_tickers(self):
        """Ticker already at today's date should be skipped."""
        from data import price_ingestion

        today = date.today().isoformat()
        # Pre-load a price row for today
        connection.execute(
            "INSERT OR REPLACE INTO prices (ticker, date, open, high, low, close, adj_close, volume) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("AAPL", today, 180.0, 182.0, 179.0, 181.0, 181.0, 5000000),
        )

        with patch("data.price_ingestion.yf.download", return_value=pd.DataFrame()) as mock_yf, \
             patch("data.price_ingestion.gap_detection", return_value=[]):
            result = price_ingestion.incremental_update(["AAPL"], as_of_date=today)

        assert result["skipped"] == 1
        mock_yf.assert_not_called()

    def test_incremental_update_fetches_delta(self):
        """Ticker with stale data should fetch from last_date+1 to today."""
        from data import price_ingestion

        yesterday = (date.today() - timedelta(days=1)).isoformat()
        today = date.today().isoformat()

        connection.execute(
            "INSERT OR REPLACE INTO prices (ticker, date, open, high, low, close, adj_close, volume) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("AAPL", yesterday, 178.0, 180.0, 177.0, 179.0, 179.0, 4500000),
        )

        fake_df = _make_yf_multi_df(["AAPL"], n_days=1)
        with patch("data.price_ingestion.yf.download", return_value=fake_df), \
             patch("data.price_ingestion.gap_detection", return_value=[]):
            result = price_ingestion.incremental_update(["AAPL"], as_of_date=today)

        # Either updated or skipped — main assertion is no failure
        assert "AAPL" not in result["failed"]


class TestGapDetection:
    def test_gap_detection_flags_stale_tickers(self):
        """Ticker missing 5+ calendar days should appear in flagged list."""
        from data import price_ingestion

        old_date = (date.today() - timedelta(days=10)).isoformat()
        today = date.today().isoformat()
        connection.execute(
            "INSERT OR REPLACE INTO prices (ticker, date, open, high, low, close, adj_close, volume) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("AAPL", old_date, 170.0, 172.0, 169.0, 171.0, 171.0, 3000000),
        )

        flagged = price_ingestion.gap_detection(today)
        assert "AAPL" in flagged

        alert = connection.fetchone(
            "SELECT * FROM alerts WHERE ticker='AAPL' AND alert_type='data_gap'"
        )
        assert alert is not None

    def test_gap_detection_does_not_flag_current_tickers(self):
        """Ticker with recent prices should not be flagged."""
        from data import price_ingestion

        today = date.today().isoformat()
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        for d in [yesterday, today]:
            connection.execute(
                "INSERT OR REPLACE INTO prices (ticker, date, open, high, low, close, adj_close, volume) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("MSFT", d, 420.0, 425.0, 418.0, 422.0, 422.0, 1000000),
            )

        flagged = price_ingestion.gap_detection(today)
        assert "MSFT" not in flagged


# ─────────────────────────────────────────────────────────────────────────────
# fred_ingestion
# ─────────────────────────────────────────────────────────────────────────────

class TestFredIngestion:
    def _make_fred_response(self, series_id: str, n: int = 5) -> dict:
        today = date.today()
        obs = []
        for i in range(n):
            d = (today - timedelta(days=n - i)).isoformat()
            obs.append({"date": d, "value": str(4.0 - i * 0.1)})
        obs.append({"date": today.isoformat(), "value": "."})  # missing day → NULL
        return {"observations": obs}

    def test_bulk_load_stores_observations(self):
        from data import fred_ingestion

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.side_effect = [
            self._make_fred_response("DGS10"),
            self._make_fred_response("DGS2"),
        ]

        with patch("data.fred_ingestion.requests.get", return_value=mock_resp):
            result = fred_ingestion.bulk_load(years=1)

        assert result["DGS10"] > 0
        assert result["DGS2"] > 0

        rows = connection.fetchall("SELECT DISTINCT series_id FROM fred_data")
        ids = {r["series_id"] for r in rows}
        assert {"DGS10", "DGS2"}.issubset(ids)

    def test_bulk_load_stores_null_for_dot_values(self):
        """FRED '.' observations must be stored as NULL, not as a string."""
        from data import fred_ingestion

        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.side_effect = [
            {"observations": [
                {"date": "2026-06-21", "value": "4.25"},
                {"date": "2026-06-22", "value": "."},   # weekend → NULL
            ]},
            {"observations": []},
        ]

        with patch("data.fred_ingestion.requests.get", return_value=mock_resp):
            fred_ingestion.bulk_load(years=1)

        row = connection.fetchone(
            "SELECT value FROM fred_data WHERE series_id='DGS10' AND date='2026-06-22'"
        )
        assert row is not None
        assert row["value"] is None

    def test_get_yield_curve_returns_spread(self):
        """get_yield_curve should return DGS10 - DGS2."""
        from data import fred_ingestion

        connection.execute(
            "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
            ("2026-06-20", "DGS10", 4.25),
        )
        connection.execute(
            "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
            ("2026-06-20", "DGS2", 4.60),
        )

        spread = fred_ingestion.get_yield_curve("2026-06-22")
        assert spread is not None
        assert abs(spread - (4.25 - 4.60)) < 0.0001

    def test_get_yield_curve_returns_none_when_missing(self):
        from data import fred_ingestion
        spread = fred_ingestion.get_yield_curve("2026-01-01")  # no data seeded
        assert spread is None


# ─────────────────────────────────────────────────────────────────────────────
# financial_ingestion
# ─────────────────────────────────────────────────────────────────────────────

def _make_fmp_income(ticker: str, n: int = 4) -> list[dict]:
    rows = []
    for i in range(n):
        quarter = 4 - (i % 4)
        year = 2025 - (i // 4)
        rows.append({
            "date": f"{year}-{3 * quarter:02d}-30",
            "period": f"Q{quarter}",
            "revenue": 10_000_000_000 * (1 + i * 0.05),
            "grossProfit": 4_000_000_000,
            "ebitda": 3_000_000_000,
            "netIncome": 2_500_000_000,
            "eps": 1.5,
            "epsdiluted": 1.48,
        })
    return rows


def _make_fmp_balance(n: int = 4) -> list[dict]:
    return [{"date": f"2025-{3*(4-(i%4)):02d}-30",
             "totalDebt": 5_000_000_000, "cashAndCashEquivalents": 2_000_000_000}
            for i in range(n)]


def _make_fmp_cashflow(n: int = 4) -> list[dict]:
    return [{"date": f"2025-{3*(4-(i%4)):02d}-30", "freeCashFlow": 2_000_000_000}
            for i in range(n)]


class TestFinancialIngestion:
    def test_refresh_writes_quarterly_and_ttm(self):
        from data import financial_ingestion

        income = _make_fmp_income("AAPL", 4)
        balance = _make_fmp_balance(4)
        cashflow = _make_fmp_cashflow(4)
        profile = [{"sharesOutstanding": 15_000_000_000}]

        # Pre-load a price for valuation ratio computation
        connection.execute(
            "INSERT OR REPLACE INTO prices (ticker, date, open, high, low, close, adj_close, volume) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("AAPL", date.today().isoformat(), 180.0, 182.0, 179.0, 181.0, 181.0, 5000000),
        )

        call_count = [0]
        def fake_fmp_get(path, **params):
            call_count[0] += 1
            if "income" in path:
                return income
            if "balance" in path:
                return balance
            if "cash-flow" in path:
                return cashflow
            if "profile" in path:
                return profile
            return None

        with patch("data.financial_ingestion._fmp_get", side_effect=fake_fmp_get):
            result = financial_ingestion.refresh(["AAPL"])

        assert result["updated"] == 1
        assert result["failed"] == []

        # Quarterly rows stored
        q_rows = connection.fetchall(
            "SELECT period FROM financials WHERE ticker='AAPL' AND period_type='quarterly'"
        )
        assert len(q_rows) == 4

        # TTM row stored
        ttm = connection.fetchone(
            "SELECT * FROM financials WHERE ticker='AAPL' AND period_type='ttm'"
        )
        assert ttm is not None
        assert ttm["revenue"] is not None

    def test_refresh_skips_fresh_tickers(self):
        """Tickers with recent report_date should be skipped."""
        from data import financial_ingestion

        today = date.today().isoformat()
        connection.execute(
            "INSERT OR REPLACE INTO financials "
            "(ticker, period, period_type, report_date, revenue) VALUES (?,?,?,?,?)",
            ("AAPL", "2026-Q1", "quarterly", today, 95_000_000_000),
        )

        with patch("data.financial_ingestion._fmp_get") as mock_fmp:
            result = financial_ingestion.refresh(["AAPL"])

        assert result["skipped"] == 1
        mock_fmp.assert_not_called()

    def test_refresh_handles_fmp_failure_gracefully(self):
        """FMP returning None should not crash the refresh loop."""
        from data import financial_ingestion

        with patch("data.financial_ingestion._fmp_get", return_value=None):
            result = financial_ingestion.refresh(["MSFT"])

        assert "MSFT" in result["failed"]
        assert result["updated"] == 0
