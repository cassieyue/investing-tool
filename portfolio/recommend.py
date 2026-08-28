"""
Top-level entry point for a full portfolio recommendation: given capital,
risk tolerance, and time horizon, computes the risky/risk-free split
(allocation_rules.py) and the optimal risky portfolio (optimizer.py), then
turns the resulting weights into per-security dollar amounts.
Read-only / compute-only — to actually commit this recommendation as open
positions, pass the returned weights and risky_capital to
position_sizing.build_allocation() explicitly, a separate, deliberate step.
This module never writes to portfolio_positions.

capital/risk_tolerance/horizon_years are all optional — if any is omitted,
it's filled in from a saved investor_profile.py profile (default name
"default"). Save one first via investor_profile.save_profile(...) so you
don't have to re-answer the same questions every time.

Caution for callers doing that hand-off — two pre-existing quirks in
position_sizing.py (not touched here) that are easy to trip over:
  (a) build_allocation() does INSERT OR REPLACE keyed on
      (allocation_name, ticker) — re-running it for the same allocation_name
      silently resets any previously closed/stopped_out position for that
      ticker back to 'open' and nulls its closed_date/closed_price, with no
      way to recover the history. Use a fresh allocation_name per rebalance,
      or check existing position status first.
  (b) check_positions() excludes any ticker missing a price on as_of_date
      from its total_value calculation, which inflates the computed
      current_weight of the remaining positions.
"""
from datetime import date

import config
from portfolio import allocation_rules, investor_profile, optimizer

_DEFAULT_CANDIDATES = list(config.SECTOR_ETFS.values())  # 11 sector ETFs


def recommend_portfolio(
    capital: float = None,
    risk_tolerance: str = None,
    horizon_years: int = None,
    candidate_tickers: list[str] = None,
    as_of_date: str = None,
    max_weight: float = 1.0,
    profile_name: str = "default",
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

    capital/risk_tolerance/horizon_years default to None; any that are None
    are filled in from investor_profile.get_profile(profile_name). Raises
    ValueError if any are still missing after that (no saved profile and
    not all three were passed explicitly).
    """
    if capital is None or risk_tolerance is None or horizon_years is None:
        profile = investor_profile.get_profile(profile_name)
        if profile is None:
            raise ValueError(
                f"No saved investor profile named {profile_name!r}, and "
                "capital/risk_tolerance/horizon_years were not all provided — "
                "call investor_profile.save_profile() first, or pass all three explicitly."
            )
        if capital is None:
            capital = profile["capital"]
        if risk_tolerance is None:
            risk_tolerance = profile["risk_tolerance"]
        if horizon_years is None:
            horizon_years = profile["horizon_years"]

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
        risky_fraction = 0.0

    return {
        "risky_fraction": risky_fraction,
        "risk_free_fraction": round(1 - risky_fraction, 2),
        "risky_capital": risky_capital,
        "risk_free_capital": risk_free_capital,
        "risky_portfolio": risky_portfolio,
        "positions": positions,
    }
