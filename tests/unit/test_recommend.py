"""
Unit tests for portfolio/recommend.py.
allocation_rules and optimizer are mocked — this module is pure composition
logic, already covered independently by their own test suites.
"""
from unittest.mock import patch

import pytest


def test_recommend_portfolio_composes_split_and_optimizer_correctly():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"XLK": 0.7, "XLF": 0.3},
            "expected_return": 0.12,
            "volatility": 0.18,
            "sharpe": 0.5,
            "risk_free_rate_used": 0.04,
        }

        result = mod.recommend_portfolio(10_000, "moderate", 10)

    mock_rules.recommend_split.assert_called_once_with("moderate", 10)
    assert result["risky_fraction"] == 0.6
    assert result["risk_free_fraction"] == pytest.approx(0.4)
    assert result["risky_capital"] == pytest.approx(6_000.0)
    assert result["risk_free_capital"] == pytest.approx(4_000.0)
    assert result["risky_portfolio"]["weights"] == {"XLK": 0.7, "XLF": 0.3}

    positions_by_ticker = {p["ticker"]: p for p in result["positions"]}
    assert positions_by_ticker["XLK"]["dollar_amount"] == pytest.approx(4_200.0)   # 6000 * 0.7
    assert positions_by_ticker["XLF"]["dollar_amount"] == pytest.approx(1_800.0)   # 6000 * 0.3


def test_recommend_portfolio_falls_back_to_full_risk_free_when_optimizer_returns_none():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        result = mod.recommend_portfolio(10_000, "moderate", 10)

    assert result["risky_portfolio"] is None
    assert result["positions"] == []
    assert result["risky_capital"] == 0.0
    assert result["risk_free_capital"] == pytest.approx(10_000.0)
    assert result["risky_fraction"] == 0.0
    assert result["risk_free_fraction"] == 1.0


def test_recommend_portfolio_defaults_candidates_to_sector_etfs():
    import config
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        mod.recommend_portfolio(5_000, "conservative", 5)

    call_args = mock_opt.compute_optimal_risky_portfolio.call_args
    passed_candidates = call_args.args[0]
    assert set(passed_candidates) == set(config.SECTOR_ETFS.values())
    assert len(passed_candidates) == 11


def test_recommend_portfolio_accepts_custom_candidate_list():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        mod.recommend_portfolio(5_000, "conservative", 5, candidate_tickers=["AAPL", "MSFT"])

    call_args = mock_opt.compute_optimal_risky_portfolio.call_args
    assert call_args.args[0] == ["AAPL", "MSFT"]


def test_recommend_portfolio_passes_max_weight_through():
    import portfolio.recommend as mod

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None

        mod.recommend_portfolio(5_000, "conservative", 5, max_weight=0.4)

    call_kwargs = mock_opt.compute_optimal_risky_portfolio.call_args.kwargs
    assert call_kwargs["max_weight"] == 0.4
