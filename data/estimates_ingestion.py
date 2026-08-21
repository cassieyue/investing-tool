"""
Analyst estimates ingestion — populates the `estimates` table.
Source: yfinance .info (free, no API key — ADR-12: no FMP dependency in this pipeline).
Field coverage is thinner than a dedicated analyst-estimates API (no per-analyst
breakdown, no revision history) — accepted tradeoff for staying key-free.
Staleness gate: skip tickers *attempted* within _STALE_DAYS (matches
financial_ingestion.py's cadence), tracked on securities.estimates_attempted_at.
"""
import logging
from datetime import date, timedelta

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_STALE_DAYS = 90

_UPSERT_SQL = """
INSERT INTO estimates (ticker, period_type, eps_est, revenue_est, updated_date)
VALUES (?, ?, ?, ?, ?)
ON CONFLICT(ticker, period_type) DO UPDATE SET
    eps_est      = excluded.eps_est,
    revenue_est  = excluded.revenue_est,
    updated_date = excluded.updated_date
"""


def refresh(tickers: list[str], max_tickers: int = None) -> dict:
    """
    For each ticker, fetch next-quarter/next-year EPS and revenue estimates
    from yfinance and upsert into `estimates`. Skips tickers attempted within
    _STALE_DAYS (regardless of outcome) — estimates_attempted_at is stamped
    on every attempt, so a permanently-failing ticker doesn't stall the
    rotation by staying at the front of the "never attempted" queue forever.
    max_tickers optionally caps how many are processed per run.
    Returns {updated, skipped, failed, budget_hit}.
    """
    updated = skipped = 0
    failed = []
    budget_hit = False
    stale_cutoff = (date.today() - timedelta(days=_STALE_DAYS)).isoformat()
    today = date.today().isoformat()

    for ticker in tickers:
        row = connection.fetchone(
            "SELECT estimates_attempted_at FROM securities WHERE ticker=?",
            (ticker,),
        )
        last_attempt = row["estimates_attempted_at"] if row else None
        if last_attempt and last_attempt > stale_cutoff:
            skipped += 1
            continue

        if max_tickers is not None and updated + len(failed) >= max_tickers:
            budget_hit = True
            logger.info("estimates_ingestion: max_tickers limit reached (%d)", max_tickers)
            break

        try:
            _refresh_one(ticker, today)
            updated += 1
        except Exception as exc:
            logger.warning("estimates_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
        finally:
            connection.execute(
                "UPDATE securities SET estimates_attempted_at=? WHERE ticker=?",
                (today, ticker),
            )

    logger.info(
        "estimates_ingestion.refresh: updated=%d skipped=%d failed=%d budget_hit=%s",
        updated, skipped, len(failed), budget_hit,
    )
    return {"updated": updated, "skipped": skipped, "failed": failed, "budget_hit": budget_hit}


_PERIOD_MAP = {
    "next_quarter": "+1q",
    "next_year":    "+1y",
}


def _refresh_one(ticker: str, today: str) -> None:
    """
    yfinance's Ticker.earnings_estimate / Ticker.revenue_estimate return
    DataFrames indexed by period code ('0q','+1q','0y','+1y') with an
    'avg' column holding the consensus estimate.
    """
    t = yf.Ticker(ticker)
    earnings_df = t.earnings_estimate
    revenue_df = t.revenue_estimate

    if (earnings_df is None or earnings_df.empty) and (revenue_df is None or revenue_df.empty):
        raise ValueError("no estimate data returned")

    wrote_any = False
    for period_type, code in _PERIOD_MAP.items():
        eps_est = _safe_avg(earnings_df, code)
        revenue_est = _safe_avg(revenue_df, code)
        if eps_est is None and revenue_est is None:
            continue
        connection.execute(_UPSERT_SQL, (ticker, period_type, eps_est, revenue_est, today))
        wrote_any = True

    if not wrote_any:
        raise ValueError("no usable estimate rows for +1q/+1y")


def _safe_avg(df, period_code: str) -> float | None:
    if df is None or df.empty or period_code not in df.index:
        return None
    val = df.loc[period_code, "avg"]
    return float(val) if val is not None else None
