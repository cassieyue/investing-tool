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
from portfolio import allocation_rules, goal_funding, investor_goals, investor_profile, optimizer, risk_bands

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
    capital = goal["capital_allocated"]

    risky_portfolio = optimizer.compute_optimal_risky_portfolio(
        candidates, as_of_date=as_of, max_weight=max_weight,
    )

    scenario = _build_scenario(risky_portfolio, profile["effective_risk_score"], horizon, capital)

    if risky_portfolio:
        # Blended by the actual split -- the two-fund separation theorem means
        # risky_portfolio["expected_return"] is the 100%-risky return, not what
        # this goal actually earns once the risk-free sleeve is mixed in.
        supported_return = (
            scenario["risky_fraction"] * risky_portfolio["expected_return"]
            + (1 - scenario["risky_fraction"]) * risky_portfolio["risk_free_rate_used"]
        )
    else:
        supported_return = None

    funding_check = goal_funding.check_goal_funding(profile, goal, supported_return, as_of)

    return {**scenario, "funding_check": funding_check}


def recommend_portfolio_scenarios(
    profile_name: str = "default",
    goal_name: str = None,
    candidate_tickers: list[str] = None,
    as_of_date: str = None,
    max_weight: float = 1.0,
) -> dict:
    """
    Returns {"matched": {...}, "more_conservative": {...} | None, "more_aggressive": {...} | None}.

    "matched" is recommend_portfolio()'s own output verbatim (including its
    real, persisted funding_check), plus "effective_risk_score_used" and
    "risk_band" (portfolio/risk_bands.py). "more_conservative"/
    "more_aggressive" reuse "matched"'s already-computed risky_portfolio --
    the optimizer runs once, not three times, since its weights are
    score-invariant per the two-fund separation theorem -- at a different,
    band-adjacent effective_risk_score. They do NOT call
    goal_funding.check_goal_funding(): they're exploratory "what if" views,
    not real audit events, so only "matched" (your actual saved profile)
    writes a goal_funding_checks row. A variant is None if your actual
    profile's effective_risk_score is already in the bottom/top qualitative
    band -- there's no adjacent band to compare against.

    Same ValueError conditions as recommend_portfolio() (goal_name omitted,
    no saved profile/goal).
    """
    matched = recommend_portfolio(
        profile_name=profile_name, goal_name=goal_name,
        candidate_tickers=candidate_tickers, as_of_date=as_of_date, max_weight=max_weight,
    )

    # Re-fetched rather than threaded through from the recommend_portfolio()
    # call above -- cheap, local reads, and this tool has no concurrency
    # (single operator, synchronous), so these should always agree with
    # what that call just used. Guarded anyway: a raw TypeError on a
    # None lookup would be a confusing failure mode for what should be
    # unreachable in practice.
    profile = investor_profile.get_latest_profile_version(profile_name)
    goal = investor_goals.get_latest_goal(profile_name, goal_name)
    if profile is None or goal is None:
        raise ValueError(
            f"profile {profile_name!r} or goal {goal_name!r} disappeared between "
            f"lookups -- this should be unreachable in a single-operator session."
        )
    as_of = as_of_date or date.today().isoformat()
    horizon = investor_goals.horizon_years(goal["target_date"], as_of)
    capital = goal["capital_allocated"]
    score = profile["effective_risk_score"]

    matched["effective_risk_score_used"] = score
    matched["risk_band"] = risk_bands.label_for_score(score)

    scenarios = {"matched": matched}
    for direction, key in (("down", "more_conservative"), ("up", "more_aggressive")):
        adjacent_score = risk_bands.adjacent_band_midpoint(score, direction)
        if adjacent_score is None:
            scenarios[key] = None
            continue
        variant = _build_scenario(matched["risky_portfolio"], adjacent_score, horizon, capital)
        variant["effective_risk_score_used"] = adjacent_score
        variant["risk_band"] = risk_bands.label_for_score(adjacent_score)
        scenarios[key] = variant

    return scenarios


def _build_scenario(risky_portfolio: dict | None, effective_risk_score: float, horizon: float, capital: float) -> dict:
    """
    Given an already-computed risky_portfolio (or None), a score, a
    horizon, and available capital, computes the risky/risk-free split and
    per-asset-class positions -- everything recommend_portfolio() returns
    except funding_check, which only "matched" (a real profile, not a
    hypothetical variant) should write. Shared by recommend_portfolio() and
    recommend_portfolio_scenarios() so the split/position math is defined
    in exactly one place.
    """
    risky_fraction = allocation_rules.recommend_split(effective_risk_score, horizon)
    risky_capital = round(capital * risky_fraction, 2)
    risk_free_capital = round(capital - risky_capital, 2)

    positions = []
    if risky_portfolio:
        for ticker, weight in risky_portfolio["weights"].items():
            positions.append({
                "ticker": ticker,
                "asset_class": _TICKER_TO_ASSET_CLASS.get(ticker),
                "weight": weight,
                "dollar_amount": round(risky_capital * weight, 2),
            })
    else:
        risky_capital = 0.0
        risk_free_capital = capital
        risky_fraction = 0.0

    return {
        "risky_fraction": risky_fraction,
        "risk_free_fraction": round(1 - risky_fraction, 4),
        "risky_capital": risky_capital,
        "risk_free_capital": risk_free_capital,
        "risky_portfolio": risky_portfolio,
        "positions": positions,
    }
