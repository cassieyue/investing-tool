"""
First-run setup: initialises the database schema and loads the S&P 500 universe.
Run once before any other jobs:  python setup.py
Safe to re-run — all writes use upsert logic.
"""
import argparse
import logging
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

import config
from db import connection
from data import security_master


def setup(universe: str = "sp500", skip_prices: bool = False) -> None:
    # 1. Ensure DB directory exists
    db_dir = Path(config.DB_PATH).parent
    db_dir.mkdir(parents=True, exist_ok=True)
    logger.info("DB path: %s", config.DB_PATH)

    # 2. Initialise schema (idempotent — CREATE TABLE IF NOT EXISTS)
    logger.info("Initialising schema...")
    connection.init_schema()
    logger.info("Schema ready.")

    # 3. Load security master
    logger.info("Loading security master (universe=%s)...", universe)
    result = security_master.refresh(universe=universe)
    logger.info(
        "Security master: %d added, %d removed, %d unchanged",
        result["added"], result["removed"], result["unchanged"],
    )

    # 4. Bulk price load (optional at setup — can be deferred for faster first run)
    if not skip_prices:
        logger.info("Starting bulk price load (5yr history)...")
        logger.info("This may take several minutes for S&P 500.")
        try:
            from data import price_ingestion
            tickers = security_master.get_active_tickers(universe=universe)
            # Include sector ETFs and macro instruments
            etf_tickers = security_master.get_active_tickers(universe="etf")
            macro_tickers = security_master.get_active_tickers(universe="macro")
            all_tickers = list(set(tickers + etf_tickers + macro_tickers))
            result = price_ingestion.bulk_load(all_tickers, years=5)
            logger.info(
                "Prices loaded: %d rows, %d tickers failed",
                result["loaded"], len(result["failed"]),
            )
            if result["failed"]:
                logger.warning("Failed tickers: %s", result["failed"][:20])
        except ImportError:
            logger.info("price_ingestion not yet built — skipping bulk price load.")
    else:
        logger.info("Skipping bulk price load (--skip-prices flag set).")

    # 5. Yield curve (^TNX / ^IRX via yfinance — no key required)
    logger.info("Loading yield curve data (5yr)...")
    try:
        from data import fred_ingestion
        yc = fred_ingestion.bulk_load(years=5)
        logger.info("Yield curve loaded: %s", yc)
    except Exception as exc:
        logger.warning("Yield curve load failed (non-fatal): %s", exc)

    # 6. Fundamentals (quarterly financials via yfinance — no key required)
    logger.info("Loading fundamentals for all tickers (this may take ~5 min)...")
    try:
        from jobs import financial_catchup
        fin = financial_catchup.run()
        logger.info(
            "Fundamentals: updated=%d skipped=%d failed=%d",
            fin["updated"], fin["skipped"], len(fin["failed"]),
        )
    except Exception as exc:
        logger.warning("Fundamentals load failed (non-fatal): %s", exc)

    logger.info("Setup complete. Run  python -m jobs.weekly  to generate the first snapshot.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Initialise the investment tool database.")
    parser.add_argument("--universe", default="sp500", help="Universe to load (default: sp500)")
    parser.add_argument(
        "--skip-prices", action="store_true",
        help="Skip the 5yr bulk price load (useful for testing schema init only)"
    )
    args = parser.parse_args()

    try:
        setup(universe=args.universe, skip_prices=args.skip_prices)
    except KeyboardInterrupt:
        logger.info("Setup interrupted.")
        sys.exit(1)
    except Exception as exc:
        logger.exception("Setup failed: %s", exc)
        sys.exit(1)
