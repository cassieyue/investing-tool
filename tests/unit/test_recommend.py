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


def test_default_candidates_are_the_asset_class_etfs_not_sector_etfs():
    """The default optimizer candidate set must be the strategic asset-class
    lineup (config.ASSET_CLASS_ETFS), not the GICS sector ETFs -- sector
    ETFs are for signals/sector_rotation.py's tactical ranking, a different
    purpose from a risk-based strategic allocation."""
    import portfolio.recommend as mod
    assert mod._DEFAULT_CANDIDATES == list(config.ASSET_CLASS_ETFS.values())
    assert set(mod._DEFAULT_CANDIDATES).isdisjoint(set(config.SECTOR_ETFS.values()))


def test_recommend_portfolio_labels_positions_with_asset_class(tmp_db):
    """Each position must carry the asset-class name it represents, not
    just the raw ticker -- so a caller can reason about "how much is in
    US Large-Cap" without knowing or caring which specific fund (VOO today)
    implements that slice."""
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"VOO": 0.7, "BND": 0.3},
            "expected_return": 0.10, "volatility": 0.12, "sharpe": 0.6, "risk_free_rate_used": 0.04,
        }
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.08,
            "is_underfunded": False, "warning": None,
        }

        result = mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    positions_by_ticker = {p["ticker"]: p for p in result["positions"]}
    assert positions_by_ticker["VOO"]["asset_class"] == "US Large-Cap"
    assert positions_by_ticker["BND"]["asset_class"] == "US Bonds"


def test_recommend_portfolio_reports_none_asset_class_for_unrecognized_tickers(tmp_db):
    """A caller who overrides candidate_tickers with something outside the
    known asset-class taxonomy (e.g. a custom or sector-ETF list) must not
    get a fabricated or incorrect asset-class label -- None, not a guess."""
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"XLK": 1.0},
            "expected_return": 0.10, "volatility": 0.12, "sharpe": 0.6, "risk_free_rate_used": 0.04,
        }
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.08,
            "is_underfunded": False, "warning": None,
        }

        result = mod.recommend_portfolio(
            profile_name="default", goal_name="retirement",
            candidate_tickers=["XLK"], as_of_date="2026-09-01",
        )

    assert result["positions"][0]["asset_class"] is None


def test_recommend_portfolio_scenarios_returns_three_labeled_scenarios(tmp_db):
    """_seed_profile_and_goal's answers score effective_risk_score=65.0
    (Moderately Aggressive, 60-80) -- down -> Moderate (40-60) midpoint 50,
    up -> Aggressive (80-100) midpoint 90."""
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.side_effect = lambda score, horizon: score / 100
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"VOO": 1.0},
            "expected_return": 0.10, "volatility": 0.12, "sharpe": 0.6, "risk_free_rate_used": 0.04,
        }
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.08,
            "is_underfunded": False, "warning": None,
        }

        scenarios = mod.recommend_portfolio_scenarios(
            profile_name="default", goal_name="retirement", as_of_date="2026-09-01",
        )

    assert scenarios["matched"]["effective_risk_score_used"] == pytest.approx(65.0)
    assert scenarios["matched"]["risk_band"] == "Moderately Aggressive"
    assert scenarios["more_conservative"]["effective_risk_score_used"] == pytest.approx(50.0)
    assert scenarios["more_conservative"]["risk_band"] == "Moderate"
    assert scenarios["more_aggressive"]["effective_risk_score_used"] == pytest.approx(90.0)
    assert scenarios["more_aggressive"]["risk_band"] == "Aggressive"

    # dollar amounts must actually differ across scenarios, in the right order
    assert (
        scenarios["more_conservative"]["risky_capital"]
        < scenarios["matched"]["risky_capital"]
        < scenarios["more_aggressive"]["risky_capital"]
    )

    # only "matched" (your real profile) writes a real funding_check --
    # the other two are hypothetical "what if" views, not audit events
    assert "funding_check" in scenarios["matched"]
    assert "funding_check" not in scenarios["more_conservative"]
    assert "funding_check" not in scenarios["more_aggressive"]
    mock_funding.check_goal_funding.assert_called_once()

    # the optimizer only runs once -- weights are score-invariant per the
    # two-fund separation theorem, so all 3 scenarios reuse the same run
    mock_opt.compute_optimal_risky_portfolio.assert_called_once()
    assert scenarios["more_conservative"]["risky_portfolio"] is scenarios["matched"]["risky_portfolio"]
    assert scenarios["more_aggressive"]["risky_portfolio"] is scenarios["matched"]["risky_portfolio"]


def test_recommend_portfolio_scenarios_omits_more_aggressive_at_top_band(tmp_db):
    """A profile already scored in the top band (Aggressive, 80-100) has no
    adjacent band above it -- more_aggressive must be None, not a guess or
    a duplicate of matched."""
    import portfolio.recommend as mod
    from portfolio import investor_profile, investor_goals
    investor_profile.save_profile_version(
        "default", {"q1": "C", "q2": "D", "q3": "C", "q4": "C"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "experienced", "growth", as_of_date="2026-09-01",
    )  # tolerance=100, capacity=100 -> effective=100 (no prior version, unsmoothed)
    investor_goals.save_goal_version(
        "default", "retirement", target_amount=20_000, target_date="2036-09-01", capital_allocated=10_000,
    )

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.side_effect = lambda score, horizon: score / 100
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"VOO": 1.0},
            "expected_return": 0.10, "volatility": 0.12, "sharpe": 0.6, "risk_free_rate_used": 0.04,
        }
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.08,
            "is_underfunded": False, "warning": None,
        }

        scenarios = mod.recommend_portfolio_scenarios(
            profile_name="default", goal_name="retirement", as_of_date="2026-09-01",
        )

    assert scenarios["matched"]["effective_risk_score_used"] == pytest.approx(100.0)
    assert scenarios["matched"]["risk_band"] == "Aggressive"
    assert scenarios["more_aggressive"] is None
    assert scenarios["more_conservative"] is not None


def test_recommend_portfolio_scenarios_degrades_gracefully_when_optimizer_returns_none(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.side_effect = lambda score, horizon: score / 100
        mock_opt.compute_optimal_risky_portfolio.return_value = None
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": None,
            "is_underfunded": True, "warning": "needs more risk",
        }

        scenarios = mod.recommend_portfolio_scenarios(
            profile_name="default", goal_name="retirement", as_of_date="2026-09-01",
        )

    for key in ("matched", "more_conservative", "more_aggressive"):
        assert scenarios[key]["risky_portfolio"] is None
        assert scenarios[key]["positions"] == []
        assert scenarios[key]["risky_capital"] == 0.0
        assert scenarios[key]["risk_free_capital"] == pytest.approx(10_000.0)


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
