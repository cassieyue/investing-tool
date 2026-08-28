"""
Corporate actions ingestion — fetches yf.Ticker(ticker).actions (splits +
dividends) and upserts into corporate_actions. Buybacks are out of scope —
no free data source exists for buyback announcements (see ADR-22).
Staleness gate: skip tickers *attempted* within _STALE_DAYS, tracked on
securities.corporate_actions_attempted_at — same pattern as
financial_ingestion.py's fundamentals_attempted_at.
"""
import logging
from datetime import date, timedelta

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_STALE_DAYS = 90

_INSERT_SQL = """
INSERT OR IGNORE INTO corporate_actions
    (ticker, action_date, action_type, value, fetched_at)
VALUES (?, ?, ?, ?, ?)
"""


def refresh(tickers: list[str], max_tickers: int = None) -> dict:
    """
    For each ticker, fetch yf.Ticker(ticker).actions (a DataFrame with
    'Dividends' and 'Stock Splits' columns, indexed by date) and upsert any
    non-zero rows. Mirrors financial_ingestion.refresh()'s oldest-first,
    attempt-stamped rotation exactly.
    Returns {updated, skipped, failed, budget_hit}.
    """
    updated = skipped = 0
    failed = []
    budget_hit = False
    stale_cutoff = (date.today() - timedelta(days=_STALE_DAYS)).isoformat()
    today = date.today().isoformat()

    for ticker in tickers:
        row = connection.fetchone(
            "SELECT corporate_actions_attempted_at FROM securities WHERE ticker=?",
            (ticker,),
        )
        last_attempt = row["corporate_actions_attempted_at"] if row else None
        if last_attempt and last_attempt > stale_cutoff:
            skipped += 1
            continue

        if max_tickers is not None and updated + len(failed) >= max_tickers:
            budget_hit = True
            break

        try:
            actions = yf.Ticker(ticker).actions
            rows_to_insert = []
            for action_date, row_data in actions.iterrows():
                iso_date = action_date.strftime("%Y-%m-%d")
                split_ratio = row_data.get("Stock Splits", 0.0)
                dividend = row_data.get("Dividends", 0.0)
                if split_ratio:
                    rows_to_insert.append((ticker, iso_date, "split", float(split_ratio), today))
                if dividend:
                    rows_to_insert.append((ticker, iso_date, "dividend", float(dividend), today))
            if rows_to_insert:
                connection.executemany(_INSERT_SQL, rows_to_insert)
            updated += 1
        except Exception as exc:
            logger.warning("corporate_actions_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
        finally:
            connection.execute(
                "UPDATE securities SET corporate_actions_attempted_at=? WHERE ticker=?",
                (today, ticker),
            )

    logger.info(
        "corporate_actions_ingestion.refresh: updated=%d skipped=%d failed=%d budget_hit=%s",
        updated, skipped, len(failed), budget_hit,
    )
    return {"updated": updated, "skipped": skipped, "failed": failed, "budget_hit": budget_hit}
