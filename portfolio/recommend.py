"""
Top-level entry point for a full ASSET-ALLOCATION recommendation: given a
saved investor profile and one of its saved goals, computes the risky/
risk-free split (allocation_rules.py, driven by the profile's
effective_risk_score and the goal's derived horizon), the optimal risky
allocation across strategic asset classes (optimizer.py, over
config.ASSET_CLASS_ETFS by default -- US Large/Mid/Small-Cap, International
Developed, Emerging Markets, Bonds, REITs), the required-risk
reconciliation (goal_funding.py), and turns the resulting weights into
per-asset-class dollar amounts.

This recommends an ASSET ALLOCATION (percentages across broad asset
classes), not a portfolio of specific securities. Each position's `ticker`
is only today's chosen REPRESENTATIVE security for pricing/optimizing that
asset class (config.ASSET_CLASS_ETFS's values) -- it is not a purchase
recommendation. Which specific fund is actually best to buy for each slice
(expense ratio, tax efficiency, what's already held, etc.) is a separate,
not-yet-built decision; swapping the representative ticker for a class
requires no change to this module. `positions` therefore carries both
`asset_class` (the thing being allocated to) and `ticker` (today's proxy
for it) -- `asset_class` is `None` for any ticker outside the known
taxonomy, e.g. if a caller overrides `candidate_tickers` with something
else (sector ETFs, individual stocks).

Read-only / compute-only -- to actually commit this recommendation as open
positions, pass the returned weights and risky_capital to
position_sizing.build_allocation() explicitly, a separate, deliberate step.
This module never writes to portfolio_positions (it does write a
goal_funding_checks row via goal_funding.check_goal_funding(), which is a
read-derived audit record, not a position).

Both profile_name and goal_name must refer to already-saved records
(investor_profile.save_profile_version() / investor_goals.save_goal_version())
-- call those first via a Claude Code session.
"""
from datetime import date

import config
from portfolio import allocation_rules, goal_funding, investor_goals, investor_profile, optimizer

_DEFAULT_CANDIDATES = list(config.ASSET_CLASS_ETFS.values())  # strategic asset-class lineup
_TICKER_TO_ASSET_CLASS = {ticker: name for name, ticker in config.ASSET_CLASS_ETFS.items()}


def recommend_portfolio(
    profile_name: str = "default",
    goal_name: str = None,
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
        positions: [{ticker, asset_class, weight, dollar_amount}, ...],
        funding_check: {implied_required_return, supported_return, is_underfunded, warning},
    }
    risky_portfolio is None if the optimizer couldn't find a valid solution
    -- in that case positions is [] and the full capital amount is reported
    as risk_free_capital.

    Raises ValueError if goal_name is omitted, if no profile is saved under
    profile_name, or if no goal is saved under (profile_name, goal_name).
    """
    if goal_name is None:
        raise ValueError("goal_name is required -- recommend_portfolio() is per-goal in Investor Profile v2")

    profile = investor_profile.get_latest_profile_version(profile_name)
    if profile is None:
        raise ValueError(
            f"No saved profile named {profile_name!r} -- call "
            f"investor_profile.save_profile_version() first."
        )

    goal = investor_goals.get_latest_goal(profile_name, goal_name)
    if goal is None:
        raise ValueError(
            f"No saved goal named {goal_name!r} under profile {profile_name!r} -- call "
            f"investor_goals.save_goal_version() first."
        )

    as_of = as_of_date or date.today().isoformat()
    candidates = candidate_tickers or _DEFAULT_CANDIDATES
    horizon = investor_goals.horizon_years(goal["target_date"], as_of)

    risky_fraction = allocation_rules.recommend_split(profile["effective_risk_score"], horizon)
    capital = goal["capital_allocated"]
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
                "asset_class": _TICKER_TO_ASSET_CLASS.get(ticker),
                "weight": weight,
                "dollar_amount": round(risky_capital * weight, 2),
            })
        # Blended by the actual split -- the two-fund separation theorem means
        # risky_portfolio["expected_return"] is the 100%-risky return, not what
        # this goal actually earns once the risk-free sleeve is mixed in.
        supported_return = (
            risky_fraction * risky_portfolio["expected_return"]
            + (1 - risky_fraction) * risky_portfolio["risk_free_rate_used"]
        )
    else:
        risky_capital = 0.0
        risk_free_capital = capital
        risky_fraction = 0.0
        supported_return = None

    funding_check = goal_funding.check_goal_funding(profile, goal, supported_return, as_of)

    return {
        "risky_fraction": risky_fraction,
        "risk_free_fraction": round(1 - risky_fraction, 4),
        "risky_capital": risky_capital,
        "risk_free_capital": risk_free_capital,
        "risky_portfolio": risky_portfolio,
        "positions": positions,
        "funding_check": funding_check,
    }
