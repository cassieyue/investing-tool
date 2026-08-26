"""
Statistical risk/return metrics — volatility, max drawdown, beta vs SPY,
Sharpe, Sortino, and pairwise price correlation — computed entirely from
prices already in the database, using the actual current risk-free rate
(data/fred_ingestion.py). No new API calls, no fundamental data.
Read-only: never writes to any table.
Minimum history: MIN_TRADING_DAYS. Below that, returns None rather than a
number computed on too little data.
price_series()/MIN_TRADING_DAYS/TRADING_DAYS_PER_YEAR are public — shared
with portfolio/optimizer.py, which needs the same price-fetching logic.
"""
import logging
from datetime import date

import numpy as np
import pandas as pd

from data import fred_ingestion
from db import connection

logger = logging.getLogger(__name__)

MIN_TRADING_DAYS = 60
TRADING_DAYS_PER_YEAR = 252
_BENCHMARK_TICKER = "SPY"


def price_series(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> pd.Series:
    """
    adj_close, oldest-first, up to lookback_days rows on/before as_of_date
    (today if not given). Index is the date string.
    """
    cutoff = as_of_date or date.today().isoformat()
    rows = connection.fetchall(
        """SELECT date, adj_close FROM prices
           WHERE ticker=? AND date<=?
           ORDER BY date DESC LIMIT ?""",
        (ticker, cutoff, lookback_days),
    )
    if not rows:
        return pd.Series(dtype=float)
    rows = list(reversed(rows))  # oldest first
    return pd.Series([r["adj_close"] for r in rows], index=[r["date"] for r in rows])


def _max_drawdown(prices: pd.Series) -> float:
    """Largest peak-to-trough decline over the series, as a negative fraction (e.g. -0.35 = -35%)."""
    running_max = prices.cummax()
    drawdown = (prices - running_max) / running_max
    return float(drawdown.min())


def _beta_vs_benchmark(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> float | None:
    """beta = cov(ticker_returns, benchmark_returns) / var(benchmark_returns), aligned by date."""
    if ticker == _BENCHMARK_TICKER:
        return 1.0
    ticker_prices = price_series(ticker, as_of_date, lookback_days)
    bench_prices = price_series(_BENCHMARK_TICKER, as_of_date, lookback_days)
    aligned = pd.DataFrame({"t": ticker_prices, "b": bench_prices}).dropna()
    if len(aligned) < MIN_TRADING_DAYS:
        return None
    t_returns = aligned["t"].pct_change().dropna()
    b_returns = aligned["b"].pct_change().dropna()
    variance = b_returns.var()
    if not variance:
        return None
    return round(float(t_returns.cov(b_returns) / variance), 4)


def _risk_free_rate(as_of_date: str = None) -> float:
    """Real rate if available; else 0.0 with a logged warning — never raises."""
    rate = fred_ingestion.get_risk_free_rate(as_of_date)
    if rate is None:
        logger.warning("No risk-free rate available as of %s — falling back to 0.0", as_of_date or date.today().isoformat())
        return 0.0
    return rate


def compute_risk_profile(ticker: str, as_of_date: str = None, lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict | None:
    """
    Returns None if fewer than MIN_TRADING_DAYS rows of price history exist
    as of as_of_date. Otherwise:
    {volatility, max_drawdown, beta, sharpe, sortino, risk_free_rate_used, trading_days_used}.
    beta/sharpe/sortino individually fall back to None (not the whole
    result) if their own inputs are insufficient.
    """
    prices = price_series(ticker, as_of_date, lookback_days)
    if len(prices) < MIN_TRADING_DAYS:
        return None

    returns = prices.pct_change().dropna()
    volatility = float(returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR))
    mean_annual_return = float(returns.mean() * TRADING_DAYS_PER_YEAR)
    rf = _risk_free_rate(as_of_date)

    beta = _beta_vs_benchmark(ticker, as_of_date, lookback_days)
    sharpe = round((mean_annual_return - rf) / volatility, 4) if volatility else None

    downside = returns[returns < 0]
    downside_dev = float(downside.std() * np.sqrt(TRADING_DAYS_PER_YEAR)) if len(downside) >= 2 else None
    sortino = round((mean_annual_return - rf) / downside_dev, 4) if downside_dev else None

    return {
        "volatility": round(volatility, 4),
        "max_drawdown": round(_max_drawdown(prices), 4),
        "beta": beta,
        "sharpe": sharpe,
        "sortino": sortino,
        "risk_free_rate_used": round(rf, 4),
        "trading_days_used": len(prices),
    }


def compute_correlation(ticker: str, other_tickers: list[str], as_of_date: str = None,
                         lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict:
    """
    Pearson correlation of daily returns between ticker and each of
    other_tickers, over the same trailing window. Returns {other_ticker: float|None}.
    None per ticker if the aligned series has <MIN_TRADING_DAYS rows or
    either side has zero variance (a flat/non-trading price).
    """
    ticker_prices = price_series(ticker, as_of_date, lookback_days)
    result = {}
    for other in other_tickers:
        other_prices = price_series(other, as_of_date, lookback_days)
        aligned = pd.DataFrame({"a": ticker_prices, "b": other_prices}).dropna()
        if len(aligned) < MIN_TRADING_DAYS:
            result[other] = None
            continue
        a_returns = aligned["a"].pct_change().dropna()
        b_returns = aligned["b"].pct_change().dropna()
        corr = a_returns.corr(b_returns)
        result[other] = round(float(corr), 4) if pd.notna(corr) else None
    return result


def check_concentration(ticker: str, allocation_name: str, as_of_date: str = None,
                         lookback_days: int = TRADING_DAYS_PER_YEAR) -> dict:
    """
    Convenience wrapper: correlation of ticker against every OPEN position in
    allocation_name. Returns {} if the allocation has no open positions
    (or only holds ticker itself).
    """
    rows = connection.fetchall(
        "SELECT ticker FROM portfolio_positions WHERE allocation_name=? AND status='open'",
        (allocation_name,),
    )
    held_tickers = [r["ticker"] for r in rows if r["ticker"] != ticker]
    if not held_tickers:
        return {}
    return compute_correlation(ticker, held_tickers, as_of_date, lookback_days)
