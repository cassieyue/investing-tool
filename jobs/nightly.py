"""
Nightly job — runs after market close (scheduled 6:30 PM ET Mon–Fri).
1. Incremental price update for all active securities
2. Fundamentals + estimates rotation — full equity universe, oldest-first,
   budget-capped per run (Phase 0.5 — replaces the old Monday-only sp500 call)
3. Daily security trend signals
4. Gap detection (runs inside price incremental update)
Logs all activity to job_log table.
"""
import argparse
import logging
import sys
import time
from datetime import date

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("nightly")

import config
from db import connection
from data import price_ingestion, security_master, financial_ingestion, estimates_ingestion

_FUNDAMENTALS_BUDGET = 350  # starting point — tune against observed yfinance throughput


def _financials_ordered_tickers() -> list[str]:
    """
    Active equities, ordered never-fetched-first then oldest-report-first.
    Feeds financial_ingestion.refresh()'s input list so the nightly budget
    rotates through the full universe instead of always hitting the same
    alphabetically-first tickers.
    """
    rows = connection.fetchall(
        """SELECT s.ticker
           FROM securities s
           LEFT JOIN (
               SELECT ticker, MAX(report_date) AS last_report
               FROM financials
               WHERE period_type = 'quarterly'
               GROUP BY ticker
           ) f ON f.ticker = s.ticker
           WHERE s.active = 1 AND s.security_type = 'equity'
           ORDER BY (f.last_report IS NOT NULL), f.last_report ASC, s.ticker ASC"""
    )
    return [r["ticker"] for r in rows]


def _estimates_ordered_tickers() -> list[str]:
    """Same ordering as _financials_ordered_tickers(), keyed off estimates.updated_date."""
    rows = connection.fetchall(
        """SELECT s.ticker
           FROM securities s
           LEFT JOIN (
               SELECT ticker, MAX(updated_date) AS last_updated
               FROM estimates
               GROUP BY ticker
           ) e ON e.ticker = s.ticker
           WHERE s.active = 1 AND s.security_type = 'equity'
           ORDER BY (e.last_updated IS NOT NULL), e.last_updated ASC, s.ticker ASC"""
    )
    return [r["ticker"] for r in rows]


def run(as_of_date: str = None) -> None:
    today = as_of_date or date.today().isoformat()

    start_ms = int(time.time() * 1000)
    job_status = "success"
    rows_processed = 0
    error_message = None

    try:
        # 1. Get active tickers (equities + ETFs + macro instruments)
        equity_tickers = security_master.get_active_tickers(universe="sp500")
        etf_tickers = security_master.get_active_tickers(universe="etf")
        macro_tickers = security_master.get_active_tickers(universe="macro")
        index_tickers = security_master.get_active_tickers(universe="index")
        all_us_equity_tickers = security_master.get_active_tickers(universe="all_us_equity")
        all_us_etf_tickers = security_master.get_active_tickers(universe="all_us_etf")
        mutual_fund_tickers = security_master.get_active_tickers(universe="mutual_fund")
        all_tickers = list(set(
            equity_tickers + etf_tickers + macro_tickers + index_tickers
            + all_us_equity_tickers + all_us_etf_tickers + mutual_fund_tickers
        ))
        logger.info("Updating prices for %d tickers (as_of=%s)", len(all_tickers), today)

        # 2. Incremental price update + gap detection
        price_result = price_ingestion.incremental_update(all_tickers, as_of_date=today)
        rows_processed += price_result["updated"]
        if price_result["failed"]:
            logger.warning(
                "Price update failed for %d tickers: %s",
                len(price_result["failed"]),
                price_result["failed"][:10],
            )
            job_status = "partial"

        logger.info(
            "Prices: updated=%d skipped=%d failed=%d",
            price_result["updated"], price_result["skipped"], len(price_result["failed"]),
        )

        # 3. Fundamentals + estimates rotation — full equity universe,
        #    oldest-first, budget-capped. Runs every night (no weekday gate).
        try:
            fin_tickers = _financials_ordered_tickers()
            fin_result = financial_ingestion.refresh(fin_tickers, max_tickers=_FUNDAMENTALS_BUDGET)
            rows_processed += fin_result["updated"]
            logger.info(
                "Financials: updated=%d skipped=%d failed=%d budget_hit=%s",
                fin_result["updated"], fin_result["skipped"],
                len(fin_result["failed"]), fin_result["budget_hit"],
            )
        except Exception as exc:
            job_status = "partial"
            logger.exception("financial_ingestion.refresh failed: %s", exc)

        try:
            est_tickers = _estimates_ordered_tickers()
            est_result = estimates_ingestion.refresh(est_tickers, max_tickers=_FUNDAMENTALS_BUDGET)
            rows_processed += est_result["updated"]
            logger.info(
                "Estimates: updated=%d skipped=%d failed=%d budget_hit=%s",
                est_result["updated"], est_result["skipped"],
                len(est_result["failed"]), est_result["budget_hit"],
            )
        except Exception as exc:
            job_status = "partial"
            logger.exception("estimates_ingestion.refresh failed: %s", exc)

        # 4. Security trend signals
        logger.info("Computing daily security trend signals...")
        try:
            from signals import security_trend
            trend_result = security_trend.compute_batch(equity_tickers + etf_tickers, today)
            rows_processed += trend_result.get("computed", 0)
            logger.info("Security trend: %s", trend_result)
        except ImportError:
            logger.info("security_trend not yet available — skipping.")

    except Exception as exc:
        job_status = "failure"
        error_message = str(exc)
        logger.exception("Nightly job failed: %s", exc)

    finally:
        duration_ms = int(time.time() * 1000) - start_ms
        connection.execute(
            """INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms, error_message)
               VALUES (?,?,?,?,?,?)""",
            ("nightly", today, job_status, rows_processed, duration_ms, error_message),
        )
        logger.info(
            "Nightly job complete: status=%s rows=%d duration=%.1fs",
            job_status, rows_processed, duration_ms / 1000,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Nightly price update + daily signals.")
    parser.add_argument("--date", default=None, help="As-of date (YYYY-MM-DD, default: today)")
    args = parser.parse_args()

    try:
        run(as_of_date=args.date)
    except KeyboardInterrupt:
        logger.info("Interrupted.")
        sys.exit(1)
