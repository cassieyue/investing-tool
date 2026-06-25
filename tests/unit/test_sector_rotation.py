"""
Unit tests for signals/sector_rotation.py.
Covers: RS ratio formula, composite weighting, ranking order, and rank_change calculation.
"""
from datetime import date, timedelta
from unittest.mock import patch

import pytest

import config
from db import connection
from signals import sector_rotation
from signals.sector_rotation import _rs_ratio

AS_OF = "2026-06-16"

# Use two sectors for lightweight tests so we're not inserting data for all 11.
SECTOR_A = "Technology"
SECTOR_B = "Financials"
ETF_A = config.SECTOR_ETFS[SECTOR_A]   # XLK
ETF_B = config.SECTOR_ETFS[SECTOR_B]   # XLF


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


# ─────────────────────────────────────────────────────────────────────────────
# _rs_ratio — pure math, no DB needed
# ─────────────────────────────────────────────────────────────────────────────

def test_rs_ratio_hand_calculated():
    """
    etf: 100 → 110 over 1 period  (10% gain)
    spy: 100 → 105 over 1 period  (5% gain)
    rs  = (110/100) / (105/100) = 1.10 / 1.05 ≈ 1.04762
    """
    etf = [100.0, 110.0]
    spy = [100.0, 105.0]
    result = _rs_ratio(etf, spy, lookback=1)
    assert result == pytest.approx(1.10 / 1.05, rel=1e-5)


def test_rs_ratio_equal_performance_is_one():
    """ETF and SPY gain the same → RS ratio = 1.0."""
    prices = [100.0, 110.0]
    assert _rs_ratio(prices, prices, lookback=1) == pytest.approx(1.0)


def test_rs_ratio_underperformance_below_one():
    """ETF up 5%, SPY up 10% → RS < 1."""
    etf = [100.0, 105.0]
    spy = [100.0, 110.0]
    result = _rs_ratio(etf, spy, lookback=1)
    assert result < 1.0
    assert result == pytest.approx(1.05 / 1.10, rel=1e-5)


def test_rs_ratio_insufficient_data_returns_none():
    """lookback=5 but only 3 data points → None."""
    prices = [100.0, 101.0, 102.0]
    assert _rs_ratio(prices, prices, lookback=5) is None


def test_rs_ratio_zero_denominator_returns_none():
    """Zero historical price → division by zero → None."""
    etf = [0.0, 110.0]
    spy = [100.0, 105.0]
    assert _rs_ratio(etf, spy, lookback=1) is None


def test_rs_ratio_longer_lookback():
    """
    5-day series, lookback=4.
    etf: 100 → 140 (40% gain), spy: 100 → 120 (20% gain)
    rs = 1.40 / 1.20 ≈ 1.1667
    """
    etf = [100.0, 110.0, 120.0, 130.0, 140.0]
    spy = [100.0, 105.0, 110.0, 115.0, 120.0]
    result = _rs_ratio(etf, spy, lookback=4)
    assert result == pytest.approx(1.40 / 1.20, rel=1e-5)


# ─────────────────────────────────────────────────────────────────────────────
# Composite score formula
# ─────────────────────────────────────────────────────────────────────────────

def test_composite_score_weights():
    """Verify 0.5 * rs_4w + 0.3 * rs_13w + 0.2 * rs_26w with known inputs."""
    rs_4w, rs_13w, rs_26w = 1.05, 1.03, 1.01
    expected = 0.5 * rs_4w + 0.3 * rs_13w + 0.2 * rs_26w
    assert expected == pytest.approx(1.036, rel=1e-4)

    # Verify config weights sum to 1.0
    assert sum(config.RS_WEIGHTS.values()) == pytest.approx(1.0)


# ─────────────────────────────────────────────────────────────────────────────
# compute() — integration with tmp_db
# ─────────────────────────────────────────────────────────────────────────────

def _insert_security(ticker: str, db_path: str) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO securities "
        "(ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,1,'2026-01-01','2026-01-01')",
        (ticker, ticker, "etf"),
        db_path=db_path,
    )


def _insert_price_series(
    ticker: str,
    start_price: float,
    end_price: float,
    n_days: int,
    db_path: str,
) -> None:
    """Insert a linearly trending price series of n_days ending on AS_OF."""
    _insert_security(ticker, db_path)
    end = date.fromisoformat(AS_OF)
    for i in range(n_days):
        frac = i / (n_days - 1) if n_days > 1 else 0
        price = start_price + frac * (end_price - start_price)
        d = (end - timedelta(days=n_days - 1 - i)).strftime("%Y-%m-%d")
        connection.execute(
            "INSERT OR REPLACE INTO prices "
            "(ticker, date, open, high, low, close, adj_close, volume) "
            "VALUES (?,?,?,?,?,?,?,0)",
            (d, ticker, price, price, price, price, price),
            db_path=db_path,
        )


def _insert_price_series_fixed(ticker, date_str, price, db, n):
    """Insert n rows of same date+price (shorthand for minimal data)."""
    # Delegate to trending with same start/end
    _insert_price_series(ticker, price, price, n, db)


# ─────────────────────────────────────────────────────────────────────────────
# Ranking order tests (using mocked _price_history to avoid full DB setup)
# ─────────────────────────────────────────────────────────────────────────────

def _make_prices(start, end, n=145):
    """Linear price series of n items from start to end."""
    return [start + (end - start) * i / (n - 1) for i in range(n)]


def test_compute_ranks_strongest_sector_first(tmp_db):
    """Sector with highest composite score gets rank 1."""
    spy_prices = _make_prices(400, 450)  # SPY +12.5%
    etf_a_prices = _make_prices(100, 130)  # XLK +30% — stronger
    etf_b_prices = _make_prices(100, 110)  # XLF +10% — weaker

    # Only test two sectors; patch SECTOR_ETFS to avoid full 11-sector DB
    two_sector_map = {SECTOR_A: ETF_A, SECTOR_B: ETF_B}

    def mock_price_history(ticker, as_of, days):
        return {
            "SPY": spy_prices,
            ETF_A: etf_a_prices,
            ETF_B: etf_b_prices,
        }.get(ticker, [])

    with patch.object(config, "SECTOR_ETFS", two_sector_map), \
         patch("signals.sector_rotation._price_history", side_effect=mock_price_history), \
         patch("signals.sector_rotation.connection.execute"), \
         patch("signals.sector_rotation._get_prior_ranks", return_value={}):
        results = sector_rotation.compute(AS_OF)

    assert len(results) == 2
    assert results[0]["rank"] == 1
    assert results[0]["sector"] == SECTOR_A   # XLK outperformed
    assert results[1]["rank"] == 2
    assert results[1]["sector"] == SECTOR_B


def test_compute_rank_change_is_prior_minus_current(tmp_db):
    """rank_change = prior_rank - current_rank (positive = improvement)."""
    spy_prices = _make_prices(400, 450)
    etf_a_prices = _make_prices(100, 130)   # stronger → rank 1
    etf_b_prices = _make_prices(100, 110)   # weaker  → rank 2

    two_sector_map = {SECTOR_A: ETF_A, SECTOR_B: ETF_B}
    # Prior state: A was rank 2, B was rank 1 (positions reversed)
    prior = {SECTOR_A: 2, SECTOR_B: 1}

    def mock_price_history(ticker, as_of, days):
        return {"SPY": spy_prices, ETF_A: etf_a_prices, ETF_B: etf_b_prices}.get(ticker, [])

    with patch.object(config, "SECTOR_ETFS", two_sector_map), \
         patch("signals.sector_rotation._price_history", side_effect=mock_price_history), \
         patch("signals.sector_rotation.connection.execute"), \
         patch("signals.sector_rotation._get_prior_ranks", return_value=prior):
        results = sector_rotation.compute(AS_OF)

    a = next(r for r in results if r["sector"] == SECTOR_A)
    b = next(r for r in results if r["sector"] == SECTOR_B)

    # A: prior=2, current=1 → change = +1 (improved)
    assert a["rank_change"] == 1
    # B: prior=1, current=2 → change = -1 (fell)
    assert b["rank_change"] == -1


def test_compute_rank_change_none_on_first_run(tmp_db):
    """No prior rank data → rank_change = None."""
    spy_prices = _make_prices(400, 450)
    etf_a_prices = _make_prices(100, 130)

    with patch.object(config, "SECTOR_ETFS", {SECTOR_A: ETF_A}), \
         patch("signals.sector_rotation._price_history",
               side_effect=lambda t, d, n: {"SPY": spy_prices, ETF_A: etf_a_prices}.get(t, [])), \
         patch("signals.sector_rotation.connection.execute"), \
         patch("signals.sector_rotation._get_prior_ranks", return_value={}):
        results = sector_rotation.compute(AS_OF)

    assert results[0]["rank_change"] is None


def test_compute_returns_empty_on_insufficient_spy_data(tmp_db):
    """If SPY has fewer rows than required → return []."""
    with patch("signals.sector_rotation._price_history", return_value=[100.0, 101.0]):
        results = sector_rotation.compute(AS_OF)
    assert results == []


def test_compute_returns_required_keys(tmp_db):
    """Each returned dict contains all expected keys."""
    spy_prices = _make_prices(400, 450)
    etf_prices = _make_prices(100, 130)

    with patch.object(config, "SECTOR_ETFS", {SECTOR_A: ETF_A}), \
         patch("signals.sector_rotation._price_history",
               side_effect=lambda t, d, n: {"SPY": spy_prices, ETF_A: etf_prices}.get(t, [])), \
         patch("signals.sector_rotation.connection.execute"), \
         patch("signals.sector_rotation._get_prior_ranks", return_value={}):
        results = sector_rotation.compute(AS_OF)

    assert len(results) == 1
    keys = set(results[0].keys())
    assert {"sector", "rs_4w", "rs_13w", "rs_26w", "composite_score", "rank", "rank_change"}.issubset(keys)
