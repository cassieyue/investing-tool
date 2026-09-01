"""
Integration test for the optimizer <-> recommend seam.
tests/unit/test_recommend.py mocks both allocation_rules and optimizer, so
nothing there proves that optimizer.compute_optimal_risky_portfolio()'s real
return shape actually composes correctly with what recommend.py destructures.
This test runs recommend_portfolio() completely unmocked against a seeded
sqlite db, mirroring the seeding patterns in tests/unit/test_optimizer.py.
No network access — prices/fred_data are seeded directly.
"""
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


def _dates(n_days: int, end: str) -> list[str]:
    end_date = date.fromisoformat(end)
    return [(end_date - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]


def _prices_from_returns(returns, start: float = 100.0) -> list[float]:
    prices = [start]
    for r in returns:
        prices.append(prices[-1] * (1 + r))
    return prices


def _seed_prices(tmp_db, ticker: str, prices: list[float], end: str) -> None:
    _seed_security(tmp_db, ticker)
    for d, p in zip(_dates(len(prices), end), prices):
        connection.execute(
            """INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (ticker, d, p, p, p, p, p),
            db_path=tmp_db,
        )


def test_recommend_portfolio_end_to_end_unmocked(tmp_db):
    import portfolio.recommend as mod
    from portfolio import investor_goals, investor_profile

    as_of = "2026-08-26"
    rng = np.random.default_rng(7)
    tickers = ["ALPHA", "BETA", "GAMMA"]
    returns = {
        "ALPHA": rng.normal(loc=0.0015, scale=0.012, size=70),
        "BETA": rng.normal(loc=0.0008, scale=0.018, size=70),
        "GAMMA": rng.normal(loc=0.0005, scale=0.02, size=70),
    }
    for ticker in tickers:
        _seed_prices(tmp_db, ticker, _prices_from_returns(returns[ticker]), end=as_of)

    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        (as_of, "^IRX", 4.0),
        db_path=tmp_db,
    )

    investor_profile.save_profile_version(
        "default",
        {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=as_of,
    )
    investor_goals.save_goal_version(
        "default", "retirement", target_amount=20_000, target_date="2036-08-26", capital_allocated=10_000,
    )

    result = mod.recommend_portfolio(
        profile_name="default", goal_name="retirement", candidate_tickers=tickers, as_of_date=as_of,
    )

    assert result["risky_portfolio"] is not None
    assert result["positions"] != []

    total_weight = sum(p["weight"] for p in result["positions"])
    assert total_weight == pytest.approx(1.0, abs=0.01)

    total_dollars = sum(p["dollar_amount"] for p in result["positions"])
    assert total_dollars == pytest.approx(result["risky_capital"], abs=1.0)
