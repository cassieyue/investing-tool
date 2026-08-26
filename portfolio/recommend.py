"""
Top-level entry point for a full portfolio recommendation: given capital,
risk tolerance, and time horizon, computes the risky/risk-free split
(allocation_rules.py) and the optimal risky portfolio (optimizer.py), then
turns the resulting weights into per-security dollar amounts.
Read-only / compute-only — to actually commit this recommendation as open
positions, pass the returned weights and risky_capital to
position_sizing.build_allocation() explicitly, a separate, deliberate step.
This module never writes to portfolio_positions.
"""
from datetime import date

import config
from portfolio import allocation_rules, optimizer

_DEFAULT_CANDIDATES = list(config.SECTOR_ETFS.values())  # 11 sector ETFs


def recommend_portfolio(
    capital: float,
    risk_tolerance: str,
    horizon_years: int,
    candidate_tickers: list[str] = None,
    as_of_date: str = None,
    max_weight: float = 1.0,
) -> dict:
    """
    Returns:
    {
        risky_fraction, risk_free_fraction,
        risky_capital, risk_free_capital,
        risky_portfolio: {weights, expected_return, volatility, sharpe, risk_free_rate_used} | None,
        positions: [{ticker, weight, dollar_amount}, ...],
    }
    risky_portfolio is None if the optimizer couldn't find a valid solution
    — in that case positions is [] and the full capital amount is reported
    as risk_free_capital.
    """
    as_of = as_of_date or date.today().isoformat()
    candidates = candidate_tickers or _DEFAULT_CANDIDATES

    risky_fraction = allocation_rules.recommend_split(risk_tolerance, horizon_years)
    risky_capital = round(capital * risky_fraction, 2)
    risk_free_capital = round(capital - risky_capital, 2)

    risky_portfolio = optimizer.compute_optimal_risky_portfolio(
        candidates, as_of_date=as_of, max_weight=max_weight,
    )

    positions = []
    if risky_portfolio:
        for ticker, weight in risky_portfolio["weights"].items():
            positions.append({
                "ticker": ticker,
                "weight": weight,
                "dollar_amount": round(risky_capital * weight, 2),
            })
    else:
        risky_capital = 0.0
        risk_free_capital = capital

    return {
        "risky_fraction": risky_fraction,
        "risk_free_fraction": round(1 - risky_fraction, 2),
        "risky_capital": risky_capital,
        "risk_free_capital": risk_free_capital,
        "risky_portfolio": risky_portfolio,
        "positions": positions,
    }
