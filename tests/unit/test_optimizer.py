"""
Unit tests for portfolio/optimizer.py.
The 2-asset "equal excess return, equal volatility, zero correlation"
analytical test is a genuine closed-form check: for two long-only assets
with identical (mean - risk_free) and identical variance and zero
covariance, the Sharpe-maximizing portfolio is also the minimum-variance
portfolio (since portfolio return is constant across any split when the
two means are equal), and the minimum-variance weights for equal-variance,
zero-correlation assets are exactly 50/50 by the standard closed-form
w1 = var2 / (var1 + var2). A discrete sine/cosine pair over one full
period has exactly zero mean, exactly equal variance, and exactly zero
covariance by construction -- no floating-point luck required.
No network access — prices/fred_data are seeded directly.
"""
import math
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
import pytest

import config
from db import connection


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


def _prices_from_returns(returns, start: float = 100.0) -> list[float]:
    prices = [start]
    for r in returns:
        prices.append(prices[-1] * (1 + r))
    return prices


def _sine_cosine_pair(period: int = 60, base_return: float = 0.0006, amplitude: float = 0.01):
    """
    Two return series over one exact discrete period: sin and cos are
    exactly orthogonal (zero covariance), have exactly equal variance, and
    both have mean == base_return, for ANY integer period. base_return must
    be > risk-free rate for the Sharpe-maximizing solution to coincide with
    the minimum-variance solution (see module docstring).
    """
    t = np.arange(period)
    returns_a = base_return + amplitude * np.sin(2 * math.pi * t / period)
    returns_b = base_return + amplitude * np.cos(2 * math.pi * t / period)
    return returns_a, returns_b


def test_two_equal_uncorrelated_assets_optimize_to_fifty_fifty(tmp_db):
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-26", "^IRX", 1.0),  # 0.01 decimal, well below base_return*252 ~= 0.15
        db_path=tmp_db,
    )

    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB"])

    assert result is not None
    assert result["weights"]["AAA"] == pytest.approx(0.5, abs=0.02)
    assert result["weights"]["BBB"] == pytest.approx(0.5, abs=0.02)


def test_default_max_weight_allows_full_concentration_into_the_better_asset(tmp_db):
    """
    'Let the math decide' (ADR-29): with a clearly dominant asset among the
    candidates, the default max_weight=1.0 must NOT prevent the optimizer
    from concentrating into it — it should weight the dominant asset well
    above a naive equal-weight (1/3) baseline.
    """
    import portfolio.optimizer as mod
    rng = np.random.default_rng(20)
    good_returns = rng.normal(loc=0.003, scale=0.01, size=64)   # high return, low vol
    mediocre_returns = rng.normal(loc=0.0001, scale=0.025, size=64)
    poor_returns = rng.normal(loc=-0.0005, scale=0.03, size=64)
    _seed_prices(tmp_db, "GOOD", _prices_from_returns(good_returns))
    _seed_prices(tmp_db, "MEDIOCRE", _prices_from_returns(mediocre_returns))
    _seed_prices(tmp_db, "POOR", _prices_from_returns(poor_returns))
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-26", "^IRX", 1.0),
        db_path=tmp_db,
    )

    result = mod.compute_optimal_risky_portfolio(["GOOD", "MEDIOCRE", "POOR"])

    assert result is not None
    assert result["weights"].get("GOOD", 0.0) > 1 / 3  # meaningfully above equal-weight


def test_returns_none_with_fewer_than_two_valid_candidates(tmp_db):
    import portfolio.optimizer as mod
    rng = np.random.default_rng(21)
    returns = rng.normal(loc=0.0005, scale=0.02, size=64)
    _seed_prices(tmp_db, "ONLY_ONE", _prices_from_returns(returns))
    _seed_security(tmp_db, "NO_PRICES")

    result = mod.compute_optimal_risky_portfolio(["ONLY_ONE", "NO_PRICES"])

    assert result is None


def test_zero_history_candidate_does_not_wipe_out_valid_candidates(tmp_db):
    """
    Regression test for the two-stage filtering fix: a candidate with zero
    price history must be excluded individually, not cause dropna() to
    drop every row of the whole aligned frame.
    """
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    _seed_security(tmp_db, "EMPTY")  # security exists, but zero price rows
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        ("2026-08-26", "^IRX", 1.0),
        db_path=tmp_db,
    )

    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB", "EMPTY"])

    assert result is not None
    assert set(result["weights"].keys()) <= {"AAA", "BBB"}
    assert "EMPTY" not in result["weights"]


def test_infeasible_caller_supplied_max_weight_returns_none(tmp_db):
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))

    # 2 candidates, each capped at 0.3 -> max combined 0.6 < 1.0, infeasible
    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB"], max_weight=0.3)

    assert result is None


def test_falls_back_to_zero_risk_free_rate_when_none_available(tmp_db):
    import portfolio.optimizer as mod
    returns_a, returns_b = _sine_cosine_pair(period=60, base_return=0.0006, amplitude=0.01)
    _seed_prices(tmp_db, "AAA", _prices_from_returns(returns_a))
    _seed_prices(tmp_db, "BBB", _prices_from_returns(returns_b))
    # no fred_data seeded at all

    result = mod.compute_optimal_risky_portfolio(["AAA", "BBB"])

    assert result is not None
    assert result["risk_free_rate_used"] == 0.0
