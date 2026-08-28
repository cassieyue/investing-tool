"""
Unit tests for signals/security_trend.py.
Expected RSI/MACD/SMA/RS values below were independently verified via a
loop-based reference implementation (Wilder's recurrence for RSI, explicit
EMA recurrence for MACD) run against the same synthetic price series used
here, confirming exact agreement with the pandas rolling()/ewm() formulas
before being written into this file — not just re-deriving the module's
own formulas. No network access — prices/securities are seeded directly.
"""
import math
from datetime import date, timedelta
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _dates(n_days: int, end: str = "2026-08-26") -> list[str]:
    end_date = date.fromisoformat(end)
    return [(end_date - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]


def _seed_security(tmp_db, ticker: str, security_type: str = "equity", sector: str = None) -> None:
    connection.execute(
        """INSERT OR IGNORE INTO securities
           (ticker, name, security_type, sector, active, created_at, updated_at)
           VALUES (?, ?, ?, ?, 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker, security_type, sector),
        db_path=tmp_db,
    )


def _seed_prices(tmp_db, ticker: str, prices: list[float], end: str = "2026-08-26") -> None:
    for d, p in zip(_dates(len(prices), end), prices):
        connection.execute(
            """INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (ticker, d, p, p, p, p, p),
            db_path=tmp_db,
        )


def _trend_series(n: int) -> list[float]:
    """Deterministic synthetic series — reproducible without a stored literal list."""
    return [100 + 10 * math.sin(i / 10) + i * 0.05 for i in range(n)]


def _sector_etf_series(n: int) -> list[float]:
    return [50 + 3 * math.sin(i / 14) + i * 0.02 for i in range(n)]


def _get_trend_row(tmp_db, ticker: str, as_of_date: str):
    return connection.fetchone(
        "SELECT * FROM security_trend WHERE date=? AND ticker=?",
        (as_of_date, ticker),
        db_path=tmp_db,
    )


def test_compute_batch_full_history_matches_independently_verified_reference_values(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "TREND", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "TREND", _trend_series(210))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    result = security_trend.compute_batch(["TREND"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "TREND", "2026-08-26")
    assert row["above_50ma"] == 1
    assert row["above_200ma"] == 1
    assert row["ma_alignment"] == 1
    assert row["rsi"] == pytest.approx(81.30, abs=0.01)
    assert row["macd_signal"] == "bearish"
    assert row["rs_vs_sector"] == pytest.approx(0.9179, abs=0.0001)


def test_compute_batch_ma200_and_alignment_none_with_partial_history(tmp_db):
    """100 days clears the 60-day gate and the 50MA/RSI/MACD warmups, but not
    the 200-day MA window — above_200ma and ma_alignment must be None, not
    False, since there is no valid 200MA to compare against."""
    from signals import security_trend

    _seed_security(tmp_db, "PARTIAL", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "PARTIAL", _trend_series(100))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(100))

    result = security_trend.compute_batch(["PARTIAL"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "PARTIAL", "2026-08-26")
    assert row["above_50ma"] in (0, 1)
    assert row["above_200ma"] is None
    assert row["ma_alignment"] is None
    assert row["rsi"] is not None
    assert row["macd_signal"] is not None


def test_compute_batch_etf_ticker_skips_macd_and_rs(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "XLK", security_type="etf", sector=None)
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    result = security_trend.compute_batch(["XLK"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "XLK", "2026-08-26")
    assert row["above_50ma"] is not None
    assert row["rsi"] is not None
    assert row["macd_signal"] is None
    assert row["rs_vs_sector"] is None


def test_compute_batch_skips_ticker_with_insufficient_history_and_logs_alert(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "NEWCO", sector="Technology")
    _seed_prices(tmp_db, "NEWCO", _trend_series(30))  # only 30 days, need 60

    result = security_trend.compute_batch(["NEWCO"], "2026-08-26")

    assert result == {"computed": 0, "skipped": 1, "failed": []}
    assert _get_trend_row(tmp_db, "NEWCO", "2026-08-26") is None
    alert = connection.fetchone(
        "SELECT * FROM alerts WHERE ticker='NEWCO' AND alert_type='data_gap'",
        db_path=tmp_db,
    )
    assert alert is not None


def test_compute_batch_rs_none_when_sector_not_in_config(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "ORPHAN", sector="Unmapped Sector")
    _seed_prices(tmp_db, "ORPHAN", _trend_series(210))

    result = security_trend.compute_batch(["ORPHAN"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    row = _get_trend_row(tmp_db, "ORPHAN", "2026-08-26")
    assert row["rs_vs_sector"] is None
    assert row["macd_signal"] is not None  # not an ETF — MACD still computed


def test_compute_batch_mixed_batch_counts(tmp_db):
    from signals import security_trend

    _seed_security(tmp_db, "FULL", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "FULL", _trend_series(210))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    _seed_security(tmp_db, "TOOSHORT", sector="Technology")
    _seed_prices(tmp_db, "TOOSHORT", _trend_series(10))

    result = security_trend.compute_batch(["FULL", "XLK", "TOOSHORT"], "2026-08-26")

    assert result == {"computed": 2, "skipped": 1, "failed": []}


def test_compute_batch_upserts_on_rerun(tmp_db):
    """Re-running for the same (date, ticker) updates the existing row rather
    than raising a PK-conflict error."""
    from signals import security_trend

    _seed_security(tmp_db, "FULL", sector="Technology")
    _seed_security(tmp_db, "XLK", security_type="etf")
    _seed_prices(tmp_db, "FULL", _trend_series(210))
    _seed_prices(tmp_db, "XLK", _sector_etf_series(210))

    security_trend.compute_batch(["FULL"], "2026-08-26")
    result = security_trend.compute_batch(["FULL"], "2026-08-26")

    assert result == {"computed": 1, "skipped": 0, "failed": []}
    rows = connection.fetchall(
        "SELECT * FROM security_trend WHERE date='2026-08-26' AND ticker='FULL'",
        db_path=tmp_db,
    )
    assert len(rows) == 1
