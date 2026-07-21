"""
Options chain snapshot ingestion.
Stores near-term calls + puts for a universe of tickers. Pure snapshot —
refreshing a ticker deletes its prior rows and inserts the current chain;
no historical accumulation.

Manual trigger only (not wired into jobs/nightly.py):
    python3 -c "from data import options_ingestion; print(options_ingestion.refresh())"
"""
import logging
from datetime import date, datetime, timedelta

import pandas as pd
import yfinance as yf

from data import security_master
from db import connection

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _kept_expirations(available: list[str], as_of: date, max_days_out: int) -> list[str]:
    """
    Filter expiration date strings to those within max_days_out calendar days
    of as_of (inclusive on both ends). A day-window is used instead of "first
    N expirations" because not every ticker has weekly options — for a
    monthly-only name, "first 3" could span 3 months, while for a
    weekly-optionable name it spans 3 weeks. A day window is consistent
    across the whole universe.
    """
    cutoff = as_of + timedelta(days=max_days_out)
    kept = []
    for exp_str in available:
        exp_date = datetime.strptime(exp_str, "%Y-%m-%d").date()
        if as_of <= exp_date <= cutoff:
            kept.append(exp_str)
    return kept


def _chain_rows(
    ticker: str, expiration: str, option_type: str, df: pd.DataFrame, snapshot_date: str
) -> list[tuple]:
    """Convert a yfinance calls/puts DataFrame into DB row tuples."""
    rows = []
    for _, r in df.iterrows():
        rows.append((
            ticker,
            expiration,
            option_type,
            _safe_float(r.get("strike")),
            _safe_float(r.get("lastPrice")),
            _safe_float(r.get("bid")),
            _safe_float(r.get("ask")),
            _safe_int(r.get("volume")),
            _safe_int(r.get("openInterest")),
            _safe_float(r.get("impliedVolatility")),
            1 if bool(r.get("inTheMoney")) else 0,
            snapshot_date,
        ))
    return rows


def _safe_float(val) -> float | None:
    try:
        f = float(val)
        return f if not pd.isna(f) else None
    except (TypeError, ValueError):
        return None


def _safe_int(val) -> int | None:
    try:
        f = float(val)
        return int(f) if not pd.isna(f) else None
    except (TypeError, ValueError):
        return None
