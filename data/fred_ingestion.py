"""
Yield curve data ingestion.
Primary source: yfinance (^TNX = 10yr Treasury, ^IRX = 3-month T-bill).
Optional: FRED API (set FRED_API_KEY env var for DGS10/DGS2 instead).
Spread = 10yr - short_rate; negative = inverted curve (recession signal).
"""
import logging
from datetime import date, timedelta

import pandas as pd
import yfinance as yf

import config
from db import connection

logger = logging.getLogger(__name__)

# yfinance tickers for yield curve
_YF_10YR = "^TNX"   # CBOE 10-Year Treasury Note yield
_YF_3MO  = "^IRX"   # 13-Week Treasury Bill (3-month proxy for short rates)

# FRED series (used if FRED_API_KEY is set)
_FRED_BASE   = "https://api.stlouisfed.org/fred"
_FRED_10YR   = "DGS10"
_FRED_2YR    = "DGS2"

# Upper bound on how old the latest on-or-before-as_of observation may be
# before get_risk_free_rate() treats it as unavailable rather than "current".
_MAX_RATE_STALENESS_DAYS = 30


def bulk_load(years: int = 5) -> dict:
    """
    Load historical yield data.
    Uses FRED if FRED_API_KEY is set, otherwise yfinance.
    Returns {series_10yr: rows, series_short: rows}.
    """
    if config.FRED_API_KEY:
        return _bulk_load_fred(years)
    return _bulk_load_yfinance(years)


def fetch_latest() -> dict:
    """Incremental fetch since last stored date."""
    if config.FRED_API_KEY:
        return _fetch_latest_fred()
    return _fetch_latest_yfinance()


def get_yield_curve(as_of_date: str) -> float | None:
    """
    Return yield curve spread (10yr - short_rate) on or before as_of_date.
    Negative = inverted. Returns None if data unavailable.
    """
    series_10yr = _FRED_10YR if config.FRED_API_KEY else _YF_10YR
    series_short = _FRED_2YR if config.FRED_API_KEY else _YF_3MO

    long_rate = _latest_value(series_10yr, as_of_date)
    short_rate = _latest_value(series_short, as_of_date)
    if long_rate is None or short_rate is None:
        return None
    return round(long_rate - short_rate, 4)


def get_risk_free_rate(as_of_date: str = None) -> float | None:
    """
    Annualized short-term risk-free rate (decimal, e.g. 0.0425 = 4.25%) as
    of as_of_date (today if not given), for use in Sharpe/Sortino ratios and
    mean-variance optimization. Sourced from the same short-maturity series
    get_yield_curve() already uses for its "short" leg — ^IRX (13-week
    T-bill) via yfinance, or FRED's DGS2 if FRED_API_KEY is set. Returns
    None if no data is available on or before as_of_date, or if the latest
    available observation is more than _MAX_RATE_STALENESS_DAYS days older
    than as_of_date (a stale rate is worse than an explicit "unavailable",
    since callers would otherwise treat it as current).
    """
    as_of = as_of_date or date.today().isoformat()
    series_short = _FRED_2YR if config.FRED_API_KEY else _YF_3MO
    row = connection.fetchone(
        """SELECT date, value FROM fred_data
           WHERE series_id=? AND date<=? AND value IS NOT NULL
           ORDER BY date DESC LIMIT 1""",
        (series_short, as_of),
    )
    if row is None:
        return None
    staleness_days = (date.fromisoformat(as_of) - date.fromisoformat(row["date"])).days
    if staleness_days > _MAX_RATE_STALENESS_DAYS:
        return None
    return round(row["value"] / 100, 4)


# ─────────────────────────────────────────────────────────────────────────────
# yfinance path (default)
# ─────────────────────────────────────────────────────────────────────────────

def _bulk_load_yfinance(years: int) -> dict:
    start = (date.today() - timedelta(days=years * 366)).strftime("%Y-%m-%d")
    end = date.today().strftime("%Y-%m-%d")
    counts = {}
    for series_id, ticker in [(_YF_10YR, _YF_10YR), (_YF_3MO, _YF_3MO)]:
        rows = _fetch_yfinance(series_id, ticker, start, end)
        if rows:
            connection.executemany(
                "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
                rows,
            )
        counts[series_id] = len(rows)
        logger.info("yfinance yield bulk_load %s: %d rows", series_id, len(rows))
    return counts


def _fetch_latest_yfinance() -> dict:
    today = date.today().strftime("%Y-%m-%d")
    counts = {}
    for series_id, ticker in [(_YF_10YR, _YF_10YR), (_YF_3MO, _YF_3MO)]:
        row = connection.fetchone(
            "SELECT MAX(date) AS last_date FROM fred_data WHERE series_id=?",
            (series_id,),
        )
        last = row["last_date"] if row and row["last_date"] else None
        start = _next_day(last) if last else (date.today() - timedelta(days=30)).strftime("%Y-%m-%d")
        rows = _fetch_yfinance(series_id, ticker, start, today)
        if rows:
            connection.executemany(
                "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
                rows,
            )
        counts[series_id] = len(rows)
        logger.info("yfinance yield fetch_latest %s: %d rows", series_id, len(rows))
    return counts


def _fetch_yfinance(series_id: str, ticker: str, start: str, end: str) -> list[tuple]:
    try:
        df = yf.download(ticker, start=start, end=end, auto_adjust=False,
                         progress=False, threads=False)
        if df.empty:
            logger.warning("yfinance returned no data for %s", ticker)
            return []
        # yfinance returns yields as percentages (e.g. 4.25 = 4.25%)
        close_col = ("Close", ticker) if isinstance(df.columns, pd.MultiIndex) else "Close"
        rows = []
        for idx, row in df.iterrows():
            val = row[close_col] if isinstance(df.columns, pd.MultiIndex) else row["Close"]
            if pd.isna(val):
                value = None
            else:
                value = round(float(val), 4)
            rows.append((pd.Timestamp(idx).strftime("%Y-%m-%d"), series_id, value))
        return rows
    except Exception as exc:
        logger.warning("yfinance yield fetch failed for %s: %s", ticker, exc)
        return []


# ─────────────────────────────────────────────────────────────────────────────
# FRED path (optional — requires FRED_API_KEY)
# ─────────────────────────────────────────────────────────────────────────────

def _bulk_load_fred(years: int) -> dict:
    import requests
    start = (date.today() - timedelta(days=years * 366)).isoformat()
    end = date.today().isoformat()
    counts = {}
    for series_id in [_FRED_10YR, _FRED_2YR]:
        rows = _fetch_fred_observations(series_id, start, end)
        if rows:
            connection.executemany(
                "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
                rows,
            )
        counts[series_id] = len(rows)
        logger.info("FRED bulk_load %s: %d rows", series_id, len(rows))
    return counts


def _fetch_latest_fred() -> dict:
    import requests
    today = date.today().isoformat()
    counts = {}
    for series_id in [_FRED_10YR, _FRED_2YR]:
        row = connection.fetchone(
            "SELECT MAX(date) AS last_date FROM fred_data WHERE series_id=?",
            (series_id,),
        )
        last = row["last_date"] if row and row["last_date"] else None
        start = _next_day(last) if last else (date.today() - timedelta(days=30)).isoformat()
        rows = _fetch_fred_observations(series_id, start, today)
        if rows:
            connection.executemany(
                "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
                rows,
            )
        counts[series_id] = len(rows)
    return counts


def _fetch_fred_observations(series_id: str, start: str, end: str) -> list[tuple]:
    import requests
    params = {
        "series_id": series_id,
        "observation_start": start,
        "observation_end": end,
        "file_type": "json",
        "api_key": config.FRED_API_KEY,
    }
    try:
        resp = requests.get(f"{_FRED_BASE}/series/observations", params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("FRED fetch failed for %s: %s", series_id, exc)
        return []
    rows = []
    for obs in data.get("observations", []):
        val_str = obs.get("value", ".")
        value = None if val_str == "." else _safe_float(val_str)
        rows.append((obs["date"], series_id, value))
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# Shared helpers
# ─────────────────────────────────────────────────────────────────────────────

def _latest_value(series_id: str, as_of_date: str) -> float | None:
    row = connection.fetchone(
        """SELECT value FROM fred_data
           WHERE series_id=? AND date<=? AND value IS NOT NULL
           ORDER BY date DESC LIMIT 1""",
        (series_id, as_of_date),
    )
    return row["value"] if row else None


def _next_day(date_str: str) -> str:
    return (date.fromisoformat(date_str) + timedelta(days=1)).isoformat()


def _safe_float(val) -> float | None:
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
