"""
Options chain snapshot ingestion.
Stores near-term calls + puts for a universe of tickers. Pure snapshot —
refreshing a ticker deletes its prior rows and inserts the current chain;
no historical accumulation.

Called weekly from jobs/weekly.py (sp500 universe) — not nightly, since
refresh() has no budget/throttle param like financial_ingestion/
estimates_ingestion/corporate_actions_ingestion do; it processes its whole
universe every call (~1,500-2,500 yfinance calls for sp500), and a 30-day-
out snapshot doesn't need daily freshness. Can still be triggered manually:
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


# ─────────────────────────────────────────────────────────────────────────────
# Orchestration
# ─────────────────────────────────────────────────────────────────────────────

_UPSERT_OPTIONS = """
INSERT OR REPLACE INTO options_chains
    (ticker, expiration, option_type, strike, last_price, bid, ask,
     volume, open_interest, implied_volatility, in_the_money, snapshot_date)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
"""


def refresh(universe: str = "sp500", max_days_out: int = 30) -> dict:
    """
    Upsert a snapshot of near-term calls + puts for every active ticker in
    universe. Each ticker's prior rows are deleted before its fresh rows are
    inserted — this is a point-in-time snapshot, not a historical log.
    Returns {tickers_processed, contracts_loaded, failed}.
    """
    tickers = security_master.get_active_tickers(universe=universe, security_type="equity")
    today = date.today()
    snapshot_date = today.isoformat()

    tickers_processed = 0
    contracts_loaded = 0
    failed = []

    for i, ticker in enumerate(tickers):
        try:
            yf_ticker = yf.Ticker(ticker)
            kept = _kept_expirations(list(yf_ticker.options), today, max_days_out)

            rows = []
            for expiration in kept:
                chain = yf_ticker.option_chain(expiration)
                rows.extend(_chain_rows(ticker, expiration, "call", chain.calls, snapshot_date))
                rows.extend(_chain_rows(ticker, expiration, "put", chain.puts, snapshot_date))

            # Delete + insert must be one atomic transaction: if the insert
            # raises (e.g. a bad row), closing without commit() implicitly
            # rolls back the DELETE too, so the ticker's prior rows survive.
            conn = connection.get_connection()
            try:
                conn.execute("DELETE FROM options_chains WHERE ticker=?", (ticker,))
                if rows:
                    conn.executemany(_UPSERT_OPTIONS, rows)
                conn.commit()
            finally:
                conn.close()

            tickers_processed += 1
            contracts_loaded += len(rows)

        except Exception as exc:
            logger.warning("options_ingestion failed for %s: %s", ticker, exc)
            _log_alert("api_error", ticker, f"options refresh failed: {exc}")
            failed.append(ticker)

        if (i + 1) % 50 == 0:
            logger.info("options_ingestion: processed %d/%d tickers", i + 1, len(tickers))

    logger.info(
        "options_ingestion.refresh(%s): tickers_processed=%d contracts_loaded=%d failed=%d",
        universe, tickers_processed, contracts_loaded, len(failed),
    )
    return {
        "tickers_processed": tickers_processed,
        "contracts_loaded": contracts_loaded,
        "failed": failed,
    }


def _log_alert(alert_type: str, ticker: str | None, message: str) -> None:
    try:
        connection.execute(
            "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,?,?,?,0)",
            (date.today().isoformat(), ticker, alert_type, message),
        )
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Read-only query helper
# ─────────────────────────────────────────────────────────────────────────────

def get_chain(ticker: str, expiration: str = None) -> list[dict]:
    """
    Read stored snapshot rows for ticker, optionally filtered to one
    expiration. No network calls — reads options_chains only.
    """
    if expiration:
        rows = connection.fetchall(
            "SELECT * FROM options_chains WHERE ticker=? AND expiration=? "
            "ORDER BY option_type, strike",
            (ticker, expiration),
        )
    else:
        rows = connection.fetchall(
            "SELECT * FROM options_chains WHERE ticker=? "
            "ORDER BY expiration, option_type, strike",
            (ticker,),
        )
    return [dict(r) for r in rows]
