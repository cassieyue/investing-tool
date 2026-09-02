"""
Scenario-matrix integration test for the full asset-allocation pipeline
(recommend.py -> allocation_rules -> optimizer -> risk_bands -> goal_funding),
completely unmocked against a seeded sqlite db (same seeding pattern as
tests/integration/test_recommend_e2e.py).

tests/unit/test_recommend.py mocks allocation_rules/optimizer/goal_funding, so
it never exercises real interactions between them. tests/unit/test_risk_bands.py
and tests/unit/test_risk_questionnaire.py cover those modules in isolation.
This file sweeps risk-score bands/boundaries, goal horizons (including the
near-term ceiling boundary and near-zero/negative horizons), and capital edge
cases through the *composed* pipeline, to catch bugs that only appear at the
seams -- exactly the kind of bug a single hand-picked scenario won't surface.

Profiles are seeded directly into investor_profile_versions (bypassing
risk_questionnaire's answer-to-score mapping, which is covered elsewhere) so
each case can target an exact effective_risk_score, including boundary values
no real questionnaire answer set can produce today (see the score=0..19
comment on _seed_profile_with_score below).
"""
from datetime import date, timedelta

import numpy as np
import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    from unittest.mock import patch
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _dates(n_days: int, end: str) -> list[str]:
    end_date = date.fromisoformat(end)
    return [(end_date - timedelta(days=n_days - 1 - i)).isoformat() for i in range(n_days)]


def _prices_from_returns(returns, start: float = 100.0) -> list[float]:
    prices = [start]
    for r in returns:
        prices.append(prices[-1] * (1 + r))
    return prices


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT OR IGNORE INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _seed_prices(tmp_db, ticker: str, prices: list[float], end: str) -> None:
    _seed_security(tmp_db, ticker)
    for d, p in zip(_dates(len(prices), end), prices):
        connection.execute(
            """INSERT INTO prices (ticker, date, open, high, low, close, adj_close, volume)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (ticker, d, p, p, p, p, p),
            db_path=tmp_db,
        )


AS_OF = "2026-09-01"


def _seed_asset_class_universe(tmp_db):
    """Seeds 90 days of distinct random-walk price history for every
    config.ASSET_CLASS_ETFS ticker plus a risk-free rate -- enough for
    optimizer.compute_optimal_risky_portfolio() to converge on a real,
    non-degenerate max-Sharpe solution (MIN_TRADING_DAYS=60)."""
    rng = np.random.default_rng(42)
    tickers = list(config.ASSET_CLASS_ETFS.values())
    for i, ticker in enumerate(tickers):
        returns = rng.normal(loc=0.0003 + i * 0.0001, scale=0.008 + i * 0.002, size=90)
        _seed_prices(tmp_db, ticker, _prices_from_returns(returns), end=AS_OF)
    connection.execute(
        "INSERT INTO fred_data (date, series_id, value) VALUES (?, ?, ?)",
        (AS_OF, "^IRX", 4.0),
        db_path=tmp_db,
    )


def _seed_profile_with_score(tmp_db, name: str, score: float):
    """Inserts an investor_profile_versions row directly with an exact
    effective_risk_score. Scores below 20.0 can never be produced by
    save_profile_version() on a first save -- every scored question's worst
    answer is worth 1/5 points (20.0), and score_capacity()'s worst bands are
    also 20.0 -- so the "Conservative" [0, 20) band is unreachable through the
    documented questionnaire flow today. Included here anyway to prove the
    downstream pipeline doesn't break if that ever changes (e.g. smoothing
    edge cases, or a future admin override)."""
    connection.execute(
        """INSERT INTO investor_profile_versions
           (name, tolerance_score, capacity_score, effective_risk_score, bound_by,
            experience_level, answers_json, market_context, created_at)
           VALUES (?, ?, ?, ?, 'tolerance', 'some', '{}', NULL, ?)""",
        (name, score, score, score, AS_OF),
        db_path=tmp_db,
    )


def _seed_goal(tmp_db, profile_name, goal_name, target_amount, target_date, capital_allocated):
    from portfolio import investor_goals
    return investor_goals.save_goal_version(
        profile_name, goal_name, target_amount=target_amount,
        target_date=target_date, capital_allocated=capital_allocated,
    )


def _assert_scenario_shape(scenario, capital):
    assert scenario["risky_fraction"] + scenario["risk_free_fraction"] == pytest.approx(1.0, abs=1e-9)
    assert scenario["risky_capital"] + scenario["risk_free_capital"] == pytest.approx(capital, abs=0.02)
    if scenario["positions"]:
        # Each position's weight is independently rounded to 4dp by the
        # optimizer, then each dollar_amount independently rounded to 2dp --
        # rounding error compounds across positions, so tolerance scales
        # with position count and capital rather than a fixed cent amount.
        total = sum(p["dollar_amount"] for p in scenario["positions"])
        tolerance = max(1.0, 0.0005 * len(scenario["positions"]) * scenario["risky_capital"])
        assert total == pytest.approx(scenario["risky_capital"], abs=tolerance)


SCORE_MATRIX = [0.0, 10.0, 19.99, 20.0, 30.0, 39.99, 40.0, 50.0, 59.99, 60.0, 70.0, 79.99, 80.0, 90.0, 100.0]


@pytest.mark.parametrize("score", SCORE_MATRIX)
def test_scenarios_across_full_score_range(tmp_db, score):
    """Every score from 0-100, including every band boundary, must produce a
    valid scenario set with no crash, correct band labels, and the right
    None-ness at the top/bottom bands."""
    import portfolio.recommend as mod
    from portfolio import risk_bands

    _seed_asset_class_universe(tmp_db)
    _seed_profile_with_score(tmp_db, "default", score)
    _seed_goal(tmp_db, "default", "matrix-goal", target_amount=20_000, target_date="2036-09-01", capital_allocated=10_000)

    scenarios = mod.recommend_portfolio_scenarios(profile_name="default", goal_name="matrix-goal", as_of_date=AS_OF)

    _assert_scenario_shape(scenarios["matched"], 10_000)
    assert scenarios["matched"]["risk_band"] == risk_bands.label_for_score(score)

    if score >= 80.0:
        assert scenarios["more_aggressive"] is None
    else:
        assert scenarios["more_aggressive"] is not None
        _assert_scenario_shape(scenarios["more_aggressive"], 10_000)
        assert scenarios["more_aggressive"]["risky_capital"] >= scenarios["matched"]["risky_capital"]

    if score < 20.0:
        assert scenarios["more_conservative"] is None
    else:
        assert scenarios["more_conservative"] is not None
        _assert_scenario_shape(scenarios["more_conservative"], 10_000)
        assert scenarios["more_conservative"]["risky_capital"] <= scenarios["matched"]["risky_capital"]


HORIZON_MATRIX = [
    -5.0,      # target date already passed
    0.0,       # target date is today
    1 / 365.25,  # due tomorrow
    0.5,
    2.99,      # just under the near-term ceiling boundary
    3.0,       # exactly at the boundary -- ceiling should NOT apply
    3.01,
    5.0, 10.0, 20.0, 40.0,
]


@pytest.mark.parametrize("horizon_years", HORIZON_MATRIX)
def test_scenarios_across_horizon_range(tmp_db, horizon_years):
    """Every horizon from a goal due tomorrow to 40 years out, including the
    exact near-term-ceiling boundary and a goal whose date already passed,
    must produce a valid, non-crashing scenario set."""
    import portfolio.recommend as mod

    _seed_asset_class_universe(tmp_db)
    _seed_profile_with_score(tmp_db, "default", 65.0)
    target_date = (date.fromisoformat(AS_OF) + timedelta(days=round(horizon_years * 365.25))).isoformat()
    _seed_goal(tmp_db, "default", "matrix-goal", target_amount=20_000, target_date=target_date, capital_allocated=10_000)

    scenarios = mod.recommend_portfolio_scenarios(profile_name="default", goal_name="matrix-goal", as_of_date=AS_OF)

    for key in ("matched", "more_conservative", "more_aggressive"):
        if scenarios[key] is not None:
            _assert_scenario_shape(scenarios[key], 10_000)

    if horizon_years < 3:
        # near-term hard ceiling (ADR-38): risky fraction capped at 0.30
        # regardless of score, so all three scenarios collapse together.
        for key in ("matched", "more_conservative", "more_aggressive"):
            if scenarios[key] is not None:
                assert scenarios[key]["risky_fraction"] <= 0.30 + 1e-9


@pytest.mark.parametrize("capital_allocated,target_amount,target_date", [
    (0, 20_000, "2036-09-01"),                              # zero capital
    (50_000, 20_000, "2036-09-01"),                         # already overfunded
    (1_000, 20_000, "2026-09-02"),                           # due tomorrow, far short -- OverflowError regression
])
def test_scenarios_with_extreme_capital_and_horizon_combinations(tmp_db, capital_allocated, target_amount, target_date):
    """Regression guard: a goal due almost immediately with capital far
    below its target must not crash goal_funding.check_goal_funding() with
    an OverflowError from (target/capital) ** (1/horizon) -- it must degrade
    to a very large (or infinite) implied_required_return and is_underfunded=True."""
    import portfolio.recommend as mod

    _seed_asset_class_universe(tmp_db)
    _seed_profile_with_score(tmp_db, "default", 65.0)
    _seed_goal(tmp_db, "default", "matrix-goal", target_amount=target_amount, target_date=target_date, capital_allocated=capital_allocated)

    scenarios = mod.recommend_portfolio_scenarios(profile_name="default", goal_name="matrix-goal", as_of_date=AS_OF)

    matched = scenarios["matched"]
    _assert_scenario_shape(matched, capital_allocated)
    if capital_allocated == 0 or target_amount > capital_allocated:
        assert matched["funding_check"]["is_underfunded"] is True
