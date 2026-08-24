"""
One-time price history backfill for tickers with zero price coverage —
all_us_etf, mutual_fund, and non-Russell3000 equities (per dev/arch-design.md
ADR-16 / dev/tech-spec.md §23.5). Not scheduled — run manually once:

    python3 -m backfill_prices

jobs/nightly.py's incremental_update() picks up ongoing daily updates for
these tickers once this backfill completes (Task 8 widens its scope).
"""
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("backfill_prices")

from data import security_master, price_ingestion
from db import connection

_GAP_UNIVERSES = ("all_us_equity", "all_us_etf", "mutual_fund", "global_index")


def find_price_gap_tickers() -> list[str]:
    """
    Return active securities in the full-market universes that have zero
    price history at all. This targets the one-time backfill gap, not
    ordinary staleness (a ticker with a few stale days is incremental_
    update()'s job, not this script's).
    """
    covered = connection.fetchall("SELECT DISTINCT ticker FROM prices")
    covered_set = {r["ticker"] for r in covered}

    gap_tickers = set()
    for universe in _GAP_UNIVERSES:
        gap_tickers.update(security_master.get_active_tickers(universe=universe))

    return sorted(gap_tickers - covered_set)


def run(years: int = 5) -> dict:
    gap = find_price_gap_tickers()
    logger.info("backfill_prices: %d tickers with zero price history", len(gap))
    result = price_ingestion.bulk_load(gap, years=years)
    logger.info(
        "backfill_prices done: loaded=%d failed=%d",
        result["loaded"], len(result["failed"]),
    )
    return result


if __name__ == "__main__":
    run()
