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
