"""
Monthly job — full security master refresh across every universe, plus
fund/ETF metadata enrichment.
Scheduled 1st of month, 6:00 AM ET (see scheduler/monthly.plist).

Fundamentals and estimates refresh moved to jobs/nightly.py as of the
Phase 0.5 addendum (2026-08-20) — see dev/arch-design.md ADR-15. Previously
they ran here monthly, scoped to sp500 ∪ russell1000; they now rotate
through the full equity universe every night.
"""
import logging
import sys
import time
from datetime import date

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("monthly")

from db import connection
from data import security_master, etf_info_ingestion

_UNIVERSES = ("sp500", "russell1000", "russell3000", "all_us_equity", "all_us_etf", "mutual_fund", "global_index")


def run(as_of_date: str = None) -> None:
    today = as_of_date or date.today().isoformat()
    start_ms = int(time.time() * 1000)
    job_status = "success"
    rows_processed = 0
    error_message = None

    try:
        # 1. Refresh every universe — each wrapped individually so one
        #    universe's failure doesn't prevent the others from running.
        for universe in _UNIVERSES:
            try:
                result = security_master.refresh(universe=universe)
                rows_processed += result["added"] + result["removed"]
                logger.info("security_master.refresh(%s): %s", universe, result)
            except Exception as exc:
                job_status = "partial"
                logger.exception("security_master.refresh(%s) failed: %s", universe, exc)

        # 2. Fund/ETF metadata enrichment (all active etf/mutual_fund securities)
        try:
            fund_result = etf_info_ingestion.refresh_etf_info()
            rows_processed += fund_result["enriched"]
            logger.info("etf_info_ingestion: %s", fund_result)
        except Exception as exc:
            job_status = "partial"
            logger.exception("etf_info_ingestion failed: %s", exc)

    except Exception as exc:
        job_status = "failure"
        error_message = str(exc)
        logger.exception("Monthly job failed: %s", exc)

    finally:
        duration_ms = int(time.time() * 1000) - start_ms
        connection.execute(
            """INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms, error_message)
               VALUES (?,?,?,?,?,?)""",
            ("monthly", today, job_status, rows_processed, duration_ms, error_message),
        )
        logger.info(
            "Monthly job complete: status=%s rows=%d duration=%.1fs",
            job_status, rows_processed, duration_ms / 1000,
        )


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        logger.info("Interrupted.")
        sys.exit(1)
