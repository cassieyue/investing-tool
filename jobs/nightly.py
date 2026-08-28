"""
Nightly job — runs after market close (scheduled 6:30 PM ET Mon–Fri).
1. Incremental price update for all active securities
2. Yield curve / risk-free rate refresh (feeds signals/macro_regime.py's
   factors and portfolio/risk_metrics.py + portfolio/optimizer.py's risk-free rate)
3. Fundamentals + estimates rotation — full equity universe, oldest-first,
   budget-capped per run (Phase 0.5 — replaces the old Monday-only sp500 call)
4. Corporate actions (splits/dividends) rotation — equity + ETF universe,
   oldest-first, budget-capped per run (Phase 0.7)
5. News headline ingestion — sp500 + curated sector/macro/index/global-index
   tickers (Phase 0.6, widened 2026-08-25 to cover market-wide and
   sector-level news, not just company-specific); classification is
   interactive, not automated, and happens outside this job
6. Daily security trend signals
7. Gap detection (runs inside price incremental update)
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
from data import price_ingestion, security_master, financial_ingestion, estimates_ingestion, news_ingestion, corporate_actions_ingestion, fred_ingestion
from signals import security_trend

_FUNDAMENTALS_BUDGET = 350  # starting point — tune against observed yfinance throughput


def _financials_ordered_tickers() -> list[str]:
    """
    Active equities, ordered never-attempted-first then least-recently-
    attempted-first. Feeds financial_ingestion.refresh()'s input list so the
    nightly budget rotates through the full universe instead of always
    hitting the same alphabetically-first tickers. fundamentals_attempted_at
    is stamped on every attempt (success or failure), so a ticker that fails
    every time still advances out of the front of the queue.
    """
    rows = connection.fetchall(
        """SELECT ticker
           FROM securities
           WHERE active = 1 AND security_type = 'equity'
           ORDER BY (fundamentals_attempted_at IS NOT NULL), fundamentals_attempted_at ASC, ticker ASC"""
    )
    return [r["ticker"] for r in rows]


def _estimates_ordered_tickers() -> list[str]:
    """Same ordering as _financials_ordered_tickers(), keyed off estimates_attempted_at."""
    rows = connection.fetchall(
        """SELECT ticker
           FROM securities
           WHERE active = 1 AND security_type = 'equity'
           ORDER BY (estimates_attempted_at IS NOT NULL), estimates_attempted_at ASC, ticker ASC"""
    )
    return [r["ticker"] for r in rows]


def _corporate_actions_ordered_tickers() -> list[str]:
    """Same ordering as _financials_ordered_tickers(), keyed off
    corporate_actions_attempted_at, covering equity + etf security types
    (funds can split/pay dividends too, unlike mutual funds' NAV-based pricing)."""
    rows = connection.fetchall(
        """SELECT ticker
           FROM securities
           WHERE active = 1 AND security_type IN ('equity', 'etf')
                 AND ticker NOT LIKE '^%'
           ORDER BY (corporate_actions_attempted_at IS NOT NULL),
                    corporate_actions_attempted_at ASC, ticker ASC"""
    )
    return [r["ticker"] for r in rows]


def run(as_of_date: str = None) -> None:
    today = as_of_date or date.today().isoformat()

    start_ms = int(time.time() * 1000)
    job_status = "success"
    rows_processed = 0
    error_message = None

    try:
        # 1. Get active tickers across all universes (curated + full-market long tail)
        equity_tickers = security_master.get_active_tickers(universe="sp500")
        etf_tickers = security_master.get_active_tickers(universe="etf")
        macro_tickers = security_master.get_active_tickers(universe="macro")
        index_tickers = security_master.get_active_tickers(universe="index")
        all_us_equity_tickers = security_master.get_active_tickers(universe="all_us_equity")
        all_us_etf_tickers = security_master.get_active_tickers(universe="all_us_etf")
        mutual_fund_tickers = security_master.get_active_tickers(universe="mutual_fund")
        global_index_tickers = security_master.get_active_tickers(universe="global_index")
        all_tickers = list(set(
            equity_tickers + etf_tickers + macro_tickers + index_tickers
            + all_us_equity_tickers + all_us_etf_tickers + mutual_fund_tickers
            + global_index_tickers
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

        # 3. Yield curve / risk-free rate refresh — cheap, independent of the
        #    ticker rotation; feeds signals/macro_regime.py's factors and
        #    portfolio/risk_metrics.py + portfolio/optimizer.py's risk-free rate
        try:
            fred_result = fred_ingestion.fetch_latest()
            logger.info("Yield curve: %s", fred_result)
        except Exception as exc:
            job_status = "partial"
            logger.exception("fred_ingestion.fetch_latest failed: %s", exc)

        # 4. Fundamentals + estimates rotation — full equity universe,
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

        # 5. Corporate actions (splits/dividends) — equity + ETF tickers,
        #    oldest-corporate_actions_attempted_at-first, same budget as fundamentals
        try:
            ca_tickers = _corporate_actions_ordered_tickers()
            ca_result = corporate_actions_ingestion.refresh(ca_tickers, max_tickers=_FUNDAMENTALS_BUDGET)
            rows_processed += ca_result["updated"]
            logger.info(
                "Corporate actions: updated=%d skipped=%d failed=%d budget_hit=%s",
                ca_result["updated"], ca_result["skipped"],
                len(ca_result["failed"]), ca_result["budget_hit"],
            )
        except Exception as exc:
            job_status = "partial"
            logger.exception("corporate_actions_ingestion.refresh failed: %s", exc)

        # 6. News headline ingestion — sp500 (company-specific) plus curated
        #    sector ETFs, macro instruments, index benchmarks, and global
        #    indices (sector/market-wide news) — same news_ingestion.refresh()
        #    used identically for all of them, just a wider ticker list.
        #    Classification happens separately, interactively.
        try:
            news_tickers = list(set(
                equity_tickers + etf_tickers + macro_tickers
                + index_tickers + global_index_tickers
            ))
            news_result = news_ingestion.refresh(news_tickers)
            logger.info(
                "News: inserted=%d skipped=%d failed=%d",
                news_result["inserted"], news_result["skipped"], len(news_result["failed"]),
            )
            if news_result["failed"]:
                job_status = "partial"
        except Exception as exc:
            job_status = "partial"
            logger.exception("news_ingestion.refresh failed: %s", exc)

        # 7. Security trend signals — MA structure, RSI, MACD, RS vs sector
        #    (signals/security_trend.py; pure computation over existing
        #    prices, no external API calls, so no budget cap needed)
        try:
            trend_result = security_trend.compute_batch(equity_tickers + etf_tickers, today)
            rows_processed += trend_result["computed"]
            logger.info("Security trend: %s", trend_result)
            if trend_result["failed"]:
                job_status = "partial"
        except Exception as exc:
            job_status = "partial"
            logger.exception("security_trend.compute_batch failed: %s", exc)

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
