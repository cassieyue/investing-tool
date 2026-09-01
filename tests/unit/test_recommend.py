"""
Unit tests for portfolio/recommend.py (per-goal, Investor Profile v2).
allocation_rules, optimizer, and goal_funding are mocked -- each has its
own test suite; investor_profile/investor_goals are exercised against a
real tmp_db since they're cheap, direct DB reads.
"""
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


def _seed_profile_and_goal(tmp_db, profile_name="default", goal_name="retirement"):
    from portfolio import investor_profile, investor_goals
    investor_profile.save_profile_version(
        profile_name,
        {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2026-09-01",
    )
    investor_goals.save_goal_version(
        profile_name, goal_name, target_amount=20_000, target_date="2036-09-01", capital_allocated=10_000,
    )


def test_recommend_portfolio_composes_split_and_optimizer_correctly(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"XLK": 0.7, "XLF": 0.3},
            "expected_return": 0.12, "volatility": 0.18, "sharpe": 0.5, "risk_free_rate_used": 0.04,
        }
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.12,
            "is_underfunded": False, "warning": None,
        }

        result = mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    assert result["risky_fraction"] == 0.6
    assert result["risk_free_fraction"] == pytest.approx(0.4)
    assert result["risky_capital"] == pytest.approx(6_000.0)   # 10,000 * 0.6
    assert result["risk_free_capital"] == pytest.approx(4_000.0)
    assert result["risky_portfolio"]["weights"] == {"XLK": 0.7, "XLF": 0.3}
    assert result["funding_check"]["is_underfunded"] is False

    positions_by_ticker = {p["ticker"]: p for p in result["positions"]}
    assert positions_by_ticker["XLK"]["dollar_amount"] == pytest.approx(4_200.0)   # 6000 * 0.7
    assert positions_by_ticker["XLF"]["dollar_amount"] == pytest.approx(1_800.0)   # 6000 * 0.3

    # Regression guard for Fix 1: supported_return must be the blended return
    # (risky_fraction * expected_return + risk_free_fraction * risk_free_rate_used),
    # not the raw 100%-risky expected_return.
    call_args = mock_funding.check_goal_funding.call_args
    blended = 0.6 * 0.12 + 0.4 * 0.04
    assert call_args.args[2] == pytest.approx(blended)


def test_recommend_portfolio_risky_and_risk_free_fractions_sum_to_one(tmp_db):
    """Fix 2 regression: risk_free_fraction must be rounded to the same
    precision (4dp) as risky_fraction, or the two can fail to sum to 1.0."""
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.6025
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"XLK": 1.0},
            "expected_return": 0.12, "volatility": 0.18, "sharpe": 0.5, "risk_free_rate_used": 0.04,
        }
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.12,
            "is_underfunded": False, "warning": None,
        }

        result = mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    assert result["risky_fraction"] == 0.6025
    assert result["risk_free_fraction"] == pytest.approx(0.3975)
    assert result["risky_fraction"] + result["risk_free_fraction"] == pytest.approx(1.0)


def test_recommend_portfolio_falls_back_to_full_risk_free_when_optimizer_returns_none(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = None
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.0,
            "is_underfunded": True, "warning": "needs more risk",
        }

        result = mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    assert result["risky_portfolio"] is None
    assert result["risky_fraction"] == 0.0
    assert result["risk_free_capital"] == pytest.approx(10_000.0)
    assert result["positions"] == []


def test_recommend_portfolio_calls_allocation_rules_with_profile_score_and_derived_horizon(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.0,
            "is_underfunded": True, "warning": None,
        }

        mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    args = mock_rules.recommend_split.call_args.args
    assert args[0] == pytest.approx(65.0)  # tolerance (3+4+3+3)/20*100=65.0, capacity=100.0, min(65,100)=65, no prior -> 65.0
    assert args[1] == pytest.approx(10.0, abs=0.01)  # target_date 2036-09-01 minus as_of 2026-09-01


def test_recommend_portfolio_raises_when_no_profile_saved(tmp_db):
    import portfolio.recommend as mod
    with pytest.raises(ValueError, match="profile"):
        mod.recommend_portfolio(profile_name="nonexistent", goal_name="retirement")


def test_recommend_portfolio_raises_when_no_goal_saved(tmp_db):
    import portfolio.recommend as mod
    from portfolio import investor_profile
    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2026-09-01",
    )
    with pytest.raises(ValueError, match="goal"):
        mod.recommend_portfolio(profile_name="default", goal_name="nonexistent")


def test_recommend_portfolio_raises_when_goal_name_omitted(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)
    with pytest.raises(ValueError, match="goal_name"):
        mod.recommend_portfolio(profile_name="default")
