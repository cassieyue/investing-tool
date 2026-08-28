"""
Optimal risky portfolio (max-Sharpe / tangency portfolio) via mean-variance
optimization — the theory-grounded half of the two-fund separation theorem.
The risky portfolio's composition is the same for every investor; only
portfolio/allocation_rules.py's risky/risk-free split varies by risk
tolerance/horizon.
Long-only, weights sum to 1. No default per-position cap — max_weight
defaults to 1.0, so the optimizer's output stands unconstrained ("let the
math decide"). A cap can still be applied by passing a smaller max_weight
explicitly.
"""
import logging
from datetime import date

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from data import fred_ingestion
from portfolio.risk_metrics import price_series, MIN_TRADING_DAYS, TRADING_DAYS_PER_YEAR

logger = logging.getLogger(__name__)


def _negative_sharpe(weights, mean_returns, cov_matrix, risk_free_rate) -> float:
    port_return = float(np.dot(weights, mean_returns))
    port_vol = float(np.sqrt(weights @ cov_matrix @ weights))
    return -(port_return - risk_free_rate) / port_vol if port_vol else 0.0


def compute_optimal_risky_portfolio(
    candidate_tickers: list[str], as_of_date: str = None,
    lookback_days: int = TRADING_DAYS_PER_YEAR, max_weight: float = 1.0,
) -> dict | None:
    """
    Returns {weights: {ticker: fraction}, expected_return, volatility, sharpe,
    risk_free_rate_used} for the max-Sharpe portfolio over candidate_tickers,
    or None if fewer than 2 candidates individually have >= MIN_TRADING_DAYS
    of price history, their aligned common window is too short, or the
    optimizer fails to converge (including the infeasible case where
    max_weight * valid_candidate_count < 1.0 -- only reachable if a caller
    passes a smaller max_weight explicitly, since the 1.0 default is never
    infeasible).
    """
    as_of = as_of_date or date.today().isoformat()

    # Filter by individual history FIRST — aligning before filtering would
    # let one empty-history ticker's all-NaN column wipe out every row via
    # dropna(), even for candidates with perfectly good history.
    price_frames = {}
    for t in candidate_tickers:
        s = price_series(t, as_of, lookback_days)
        if len(s) >= MIN_TRADING_DAYS:
            price_frames[t] = s
    if len(price_frames) < 2:
        logger.info("compute_optimal_risky_portfolio: fewer than 2 candidates with sufficient history")
        return None

    aligned = pd.DataFrame(price_frames).dropna()
    valid_tickers = list(aligned.columns)
    if len(aligned) < MIN_TRADING_DAYS or len(valid_tickers) < 2:
        ranges = {t: (s.index.min(), s.index.max()) for t, s in price_frames.items()}
        logger.warning(
            "compute_optimal_risky_portfolio: insufficient aligned history (%d days, "
            "%d candidates) despite each candidate individually passing the >= "
            "MIN_TRADING_DAYS filter — likely non-overlapping date ranges "
            "(delisted/acquired/stale-ingestion ticker). Candidate date ranges: %s",
            len(aligned), len(valid_tickers), ranges,
        )
        return None

    returns = aligned[valid_tickers].pct_change().dropna()
    mean_returns = returns.mean() * TRADING_DAYS_PER_YEAR
    cov_matrix = returns.cov() * TRADING_DAYS_PER_YEAR

    rate = fred_ingestion.get_risk_free_rate(as_of)
    if rate is None:
        logger.warning("No risk-free rate available as of %s — falling back to 0.0", as_of)
        rate = 0.0

    n = len(valid_tickers)
    initial_guess = np.repeat(1.0 / n, n)
    bounds = [(0.0, max_weight) for _ in range(n)]
    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 1.0}]

    result = minimize(
        _negative_sharpe, initial_guess,
        args=(mean_returns.values, cov_matrix.values, rate),
        method="SLSQP", bounds=bounds, constraints=constraints,
    )
    if not result.success:
        logger.warning("Optimizer did not converge for %s: %s", valid_tickers, result.message)
        return None

    weights = {t: round(float(w), 4) for t, w in zip(valid_tickers, result.x) if w > 0.0001}
    port_return = float(np.dot(result.x, mean_returns.values))
    port_vol = float(np.sqrt(result.x @ cov_matrix.values @ result.x))
    sharpe = round((port_return - rate) / port_vol, 4) if port_vol else None

    return {
        "weights": weights,
        "expected_return": round(port_return, 4),
        "volatility": round(port_vol, 4),
        "sharpe": sharpe,
        "risk_free_rate_used": round(rate, 4),
    }
