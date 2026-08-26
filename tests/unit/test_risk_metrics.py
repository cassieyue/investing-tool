"""
Unit tests for portfolio/risk_metrics.py.
All expected values are computed independently in this file (via numpy on
the same raw synthetic arrays used to seed prices), not by re-deriving the
module's own formulas — a genuine hand/independent check, not a tautology.
No network access — prices/fred_data are seeded directly.
"""
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
import pytest

import config
from db import connection

TRADING_DAYS_PER_YEAR = 252


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT OR IGNORE INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _dates(n_days: int, end: str = "2026-08-26") -> list[str]:
    end_date = date.fromisoformat(end)
    return [(end_date - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]


def _seed_prices(tmp_db, ticker: str, prices: list[float], end: str = "2026-08-26") -> None:
    _seed_security(tmp_db, ticker)
    for d, p in zip(_dates(len(prices), end), prices):
        connection.execute(
            """INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (ticker, d, p, p, p, p, p),
            db_path=tmp_db,
        )


def _seed_risk_free_rate(tmp_db, pct: float, end: str = "2026-08-26") -> None:
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        (end, "^IRX", pct),
        db_path=tmp_db,
    )


def _synthetic_returns(n: int, mean: float, std: float, seed: int) -> np.ndarray:
    """Deterministic pseudo-random daily returns, reproducible across runs."""
    rng = np.random.default_rng(seed)
    return rng.normal(loc=mean, scale=std, size=n)


def _prices_from_returns(returns: np.ndarray, start: float = 100.0) -> list[float]:
    prices = [start]
    for r in returns:
        prices.append(prices[-1] * (1 + r))
    return prices


# ─────────────────────────────────────────────────────────────────────────────
# compute_risk_profile — insufficient history
# ─────────────────────────────────────────────────────────────────────────────

def test_compute_risk_profile_returns_none_for_insufficient_history(tmp_db):
    import portfolio.risk_metrics as mod
    _seed_prices(tmp_db, "NEWCO", [100.0] * 30)  # only 30 rows, need 60

    result = mod.compute_risk_profile("NEWCO")

    assert result is None


def test_compute_risk_profile_returns_none_for_missing_ticker(tmp_db):
    import portfolio.risk_metrics as mod

    result = mod.compute_risk_profile("NOPRICE")

    assert result is None


# ─────────────────────────────────────────────────────────────────────────────
# compute_risk_profile — volatility, max drawdown, Sharpe, Sortino
# against independently-computed reference values
# ─────────────────────────────────────────────────────────────────────────────

def test_compute_risk_profile_matches_independently_computed_volatility_and_sharpe(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0008, std=0.02, seed=1)
    prices = _prices_from_returns(returns)  # 65 prices -> 64 returns
    _seed_prices(tmp_db, "AAA", prices)
    _seed_risk_free_rate(tmp_db, pct=4.0)  # 0.04 decimal

    result = mod.compute_risk_profile("AAA")

    assert result is not None
    expected_vol = float(np.std(returns, ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR))
    expected_mean_annual = float(np.mean(returns) * TRADING_DAYS_PER_YEAR)
    expected_sharpe = (expected_mean_annual - 0.04) / expected_vol
    assert result["volatility"] == pytest.approx(expected_vol, rel=1e-3)
    assert result["sharpe"] == pytest.approx(expected_sharpe, rel=1e-3)
    assert result["risk_free_rate_used"] == pytest.approx(0.04)
    assert result["trading_days_used"] == 65


def test_compute_risk_profile_matches_independently_computed_max_drawdown(tmp_db):
    import portfolio.risk_metrics as mod
    # Deterministic: up to 120, down to 80, back to 110 -- 61 flat days first
    # to satisfy the 60-day minimum, then the peak/trough pattern.
    prices = [100.0] * 60 + [120.0, 80.0, 110.0]
    _seed_prices(tmp_db, "BBB", prices)

    result = mod.compute_risk_profile("BBB")

    assert result is not None
    # Peak 120 -> trough 80: drawdown = (80-120)/120 = -0.3333...
    assert result["max_drawdown"] == pytest.approx(-1 / 3, rel=1e-3)


def test_compute_risk_profile_sortino_uses_only_downside_returns(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.015, seed=2)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "CCC", prices)
    _seed_risk_free_rate(tmp_db, pct=2.0)

    result = mod.compute_risk_profile("CCC")

    downside = returns[returns < 0]
    expected_downside_dev = float(np.std(downside, ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR))
    expected_mean_annual = float(np.mean(returns) * TRADING_DAYS_PER_YEAR)
    expected_sortino = (expected_mean_annual - 0.02) / expected_downside_dev
    assert result["sortino"] == pytest.approx(expected_sortino, rel=1e-3)


def test_compute_risk_profile_falls_back_to_zero_when_no_risk_free_rate(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=3)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "DDD", prices)
    # no fred_data seeded at all

    result = mod.compute_risk_profile("DDD")

    assert result is not None
    assert result["risk_free_rate_used"] == 0.0


# ─────────────────────────────────────────────────────────────────────────────
# compute_risk_profile — beta
# ─────────────────────────────────────────────────────────────────────────────

def test_beta_is_exactly_two_for_a_2x_leveraged_copy_of_spy(tmp_db):
    import portfolio.risk_metrics as mod
    spy_returns = _synthetic_returns(n=64, mean=0.0006, std=0.018, seed=4)
    spy_prices = _prices_from_returns(spy_returns)
    ticker_returns = 2.0 * spy_returns  # exact linear scaling -> beta == 2.0 algebraically
    ticker_prices = _prices_from_returns(ticker_returns)
    _seed_prices(tmp_db, "SPY", spy_prices)
    _seed_prices(tmp_db, "LEVERED", ticker_prices)

    result = mod.compute_risk_profile("LEVERED")

    assert result is not None
    assert result["beta"] == pytest.approx(2.0, rel=1e-3)


def test_beta_is_one_for_spy_itself(tmp_db):
    import portfolio.risk_metrics as mod
    spy_returns = _synthetic_returns(n=64, mean=0.0006, std=0.018, seed=5)
    spy_prices = _prices_from_returns(spy_returns)
    _seed_prices(tmp_db, "SPY", spy_prices)

    result = mod.compute_risk_profile("SPY")

    assert result["beta"] == 1.0


def test_beta_is_none_when_benchmark_itself_lacks_history(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=6)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "SOLO", prices)
    # no SPY prices seeded at all

    result = mod.compute_risk_profile("SOLO")

    assert result is not None
    assert result["beta"] is None
    assert result["volatility"] is not None  # rest of the profile still populates


# ─────────────────────────────────────────────────────────────────────────────
# compute_correlation
# ─────────────────────────────────────────────────────────────────────────────

def test_compute_correlation_is_exactly_one_for_identical_series(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=7)
    prices = _prices_from_returns(returns)
    _seed_prices(tmp_db, "AAA", prices)
    _seed_prices(tmp_db, "BBB", prices)  # identical series

    result = mod.compute_correlation("AAA", ["BBB"])

    assert result["BBB"] == pytest.approx(1.0, abs=1e-6)


def test_compute_correlation_is_exactly_negative_one_for_inverted_series(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=8)
    prices_a = _prices_from_returns(returns)
    prices_b = _prices_from_returns(-returns)  # exact negation
    _seed_prices(tmp_db, "AAA", prices_a)
    _seed_prices(tmp_db, "BBB", prices_b)

    result = mod.compute_correlation("AAA", ["BBB"])

    assert result["BBB"] == pytest.approx(-1.0, abs=1e-6)


def test_compute_correlation_is_none_for_a_flat_zero_variance_series(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=9)
    prices_a = _prices_from_returns(returns)
    _seed_prices(tmp_db, "AAA", prices_a)
    _seed_prices(tmp_db, "FLAT", [100.0] * 65)

    result = mod.compute_correlation("AAA", ["FLAT"])

    assert result["FLAT"] is None


def test_compute_correlation_is_none_for_insufficient_aligned_history(tmp_db):
    import portfolio.risk_metrics as mod
    returns = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=10)
    prices_a = _prices_from_returns(returns)
    _seed_prices(tmp_db, "AAA", prices_a)
    _seed_prices(tmp_db, "SHORT", [100.0, 101.0, 99.0])

    result = mod.compute_correlation("AAA", ["SHORT"])

    assert result["SHORT"] is None


# ─────────────────────────────────────────────────────────────────────────────
# check_concentration
# ─────────────────────────────────────────────────────────────────────────────

def test_check_concentration_returns_correlation_against_each_open_position(tmp_db):
    import portfolio.risk_metrics as mod
    returns_a = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=11)
    returns_b = _synthetic_returns(n=64, mean=0.0004, std=0.018, seed=12)
    returns_c = _synthetic_returns(n=64, mean=0.0006, std=0.022, seed=13)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    _seed_prices(tmp_db, "CCC", _prices_from_returns(returns_c))
    connection.execute(
        """INSERT INTO portfolio_positions
           (allocation_name, ticker, target_weight, entry_date, entry_price, shares,
            dollar_amount, stop_loss_pct, stop_loss_price, rebalance_band_pct, status)
           VALUES ('test_alloc', 'BBB', 0.5, '2026-07-01', 100, 10, 1000, 0.25, 75, 0.2, 'open')""",
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO portfolio_positions
           (allocation_name, ticker, target_weight, entry_date, entry_price, shares,
            dollar_amount, stop_loss_pct, stop_loss_price, rebalance_band_pct, status)
           VALUES ('test_alloc', 'CCC', 0.5, '2026-07-01', 100, 10, 1000, 0.25, 75, 0.2, 'closed')""",
        db_path=tmp_db,
    )

    result = mod.check_concentration("AAA", "test_alloc")

    assert set(result.keys()) == {"BBB"}  # CCC excluded: status='closed', not open


def test_check_concentration_excludes_the_ticker_itself(tmp_db):
    import portfolio.risk_metrics as mod
    returns_a = _synthetic_returns(n=64, mean=0.0005, std=0.02, seed=14)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    connection.execute(
        """INSERT INTO portfolio_positions
           (allocation_name, ticker, target_weight, entry_date, entry_price, shares,
            dollar_amount, stop_loss_pct, stop_loss_price, rebalance_band_pct, status)
           VALUES ('test_alloc', 'AAA', 1.0, '2026-07-01', 100, 10, 1000, 0.25, 75, 0.2, 'open')""",
        db_path=tmp_db,
    )

    result = mod.check_concentration("AAA", "test_alloc")

    assert result == {}


def test_check_concentration_returns_empty_dict_for_allocation_with_no_open_positions(tmp_db):
    import portfolio.risk_metrics as mod

    result = mod.check_concentration("AAA", "nonexistent_alloc")

    assert result == {}
