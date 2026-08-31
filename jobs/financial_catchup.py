"""
Financial catchup job — loads/refreshes fundamentals for S&P 500 tickers.
Source: yfinance (free, no API key required, no daily rate limit).

NOT SCHEDULED — one-time/manual tool only. Originally intended to also run
weekly, but jobs/nightly.py's Phase 0.5 fundamentals rotation (full active
equity universe, oldest-first, budget-capped every night — see nightly.py's
own comment: "replaces the old Monday-only sp500 call") now covers ongoing
refresh; job_log confirms this has only run once, 2026-06-22, since nightly
took over. Keep this around for its original purpose: populating fundamentals
in bulk right after a from-scratch setup/DB rebuild, or an ad hoc sp500-only
check, not as part of any recurring pipeline. The 90-day staleness gate
skips tickers already fresh.

Usage:
    python3 jobs/financial_catchup.py              # all stale tickers
    python3 jobs/financial_catchup.py --max 50     # throttle if needed
    python3 jobs/financial_catchup.py --dry-run    # show stale tickers only
"""
import argparse
import logging
import sys
import time
from datetime import date, timedelta

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("financial_catchup")

from db import connection
from data import financial_ingestion, security_master


def _stale_tickers(universe_tickers: list[str]) -> list[str]:
    cutoff = (date.today() - timedelta(days=financial_ingestion._STALE_DAYS)).isoformat()
    stale = []
    for ticker in universe_tickers:
        row = connection.fetchone(
            """SELECT MAX(report_date) AS last_report
               FROM financials WHERE ticker=? AND period_type='quarterly'""",
            (ticker,),
        )
        last = row["last_report"] if row else None
        if not last or last <= cutoff:
            stale.append(ticker)
    return stale


def run(max_tickers: int = None, dry_run: bool = False) -> dict:
    today = date.today().isoformat()
    start_ms = int(time.time() * 1000)

    sp500 = sorted(security_master.get_active_tickers(universe="sp500"))
    stale = _stale_tickers(sp500)

    logger.info(
        "S&P 500: %d total | %d stale | max_tickers=%s",
        len(sp500), len(stale), max_tickers or "all",
    )

    if dry_run:
        preview = stale[:max_tickers] if max_tickers else stale
        logger.info("DRY RUN — %d tickers would be fetched:", len(preview))
        for t in preview:
            logger.info("  %s", t)
        return {"dry_run": True, "stale_total": len(stale), "would_fetch": len(preview)}

    if not stale:
        logger.info("All S&P 500 financials are current.")
        _log_job(today, "success", 0, int(time.time() * 1000) - start_ms, None)
        return {"updated": 0, "skipped": 0, "failed": [], "stale_remaining": 0}

    result = financial_ingestion.refresh(stale, max_tickers=max_tickers)
    stale_remaining = max(0, len(stale) - result["updated"] - len(result["failed"]))

    logger.info(
        "Done: updated=%d skipped=%d failed=%d stale_remaining=%d",
        result["updated"], result["skipped"], len(result["failed"]), stale_remaining,
    )

    duration_ms = int(time.time() * 1000) - start_ms
    status = "success" if not result["failed"] else "partial"
    _log_job(today, status, result["updated"], duration_ms,
             f"failed: {result['failed']}" if result["failed"] else None)

    return {**result, "stale_remaining": stale_remaining}


def _log_job(run_date, status, rows, duration_ms, error_message):
    try:
        connection.execute(
            """INSERT INTO job_log
               (job_name, run_date, status, rows_processed, duration_ms, error_message)
               VALUES (?,?,?,?,?,?)""",
            ("financial_catchup", run_date, status, rows, duration_ms, error_message),
        )
    except Exception as exc:
        logger.warning("Failed to write job_log: %s", exc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load/refresh S&P 500 fundamentals via yfinance.")
    parser.add_argument("--max", type=int, default=None, dest="max_tickers",
                        help="Cap number of tickers to process (default: all stale)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show stale tickers without fetching")
    args = parser.parse_args()

    try:
        run(max_tickers=args.max_tickers, dry_run=args.dry_run)
    except KeyboardInterrupt:
        logger.info("Interrupted.")
        sys.exit(1)
