"""
Weekly job — runs Monday 7:00 AM local time, before market open.
1. Sector rotation ranking (signals/sector_rotation.py) — feeds sector_ranks,
   read by screener's sector_rank_max/sector_rank_score filter and factor
2. Macro regime scoring (signals/macro_regime.py) — feeds macro_signals
3. Screener run, growth_momentum profile (screener/screener.py) — ranks
   candidates from security_trend/sector_ranks/financials, writes the
   exclusion log
4. Options chain snapshot (data/options_ingestion.py) — sp500 universe,
   30-day-out window. Weekly, not nightly: options_ingestion.refresh() has
   no budget/throttle param (unlike financial_ingestion/estimates_ingestion/
   corporate_actions_ingestion) — it processes its whole universe every
   call, ~1,500-2,500 yfinance calls for sp500. A 30-day snapshot doesn't
   need daily freshness, so weekly avoids adding that load to the already-
   long nightly run.
5. Automated snapshot (reports/snapshot.py) — no AI theses (arch-design.md
   §4 step 8). Independent of step 4 — a snapshot failure shouldn't block
   options data from having been refreshed, and vice versa. Marks this
   week's alerts delivered=1.

Per ADR-33 (dev/arch-design.md §17.1): fred_ingestion.fetch_latest() is
intentionally NOT called here — jobs/nightly.py already refreshes fred_data
every weekday night (ADR-31), so it's guaranteed fresh before this job runs
Monday morning. ai/thesis.py and mcp_server/ now exist but are
interactive-only (ADR-05/ADR-08) — nothing for weekly.py to call.
tracking/performance.py, tracking/thesis_integrity.py, and
tracking/earnings_calendar.py still don't exist (dev-plan.md Week 9-10);
this job will need a follow-up edit once they're built, the same
incremental-wiring pattern jobs/nightly.py has already gone through across
every phase this project has shipped. reports/digest.py exists but is
on-demand only per arch-design.md's module responsibility table — it is
never called from here.

Logs all activity to job_log table (job_name='weekly').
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
logger = logging.getLogger("weekly")

from data import options_ingestion
from db import connection
from reports import snapshot
from signals import sector_rotation, macro_regime
from screener import screener

_SCREENER_PROFILE = "growth_momentum"
_OPTIONS_UNIVERSE = "sp500"


def run(as_of_date: str = None) -> None:
    today = as_of_date or date.today().isoformat()

    start_ms = int(time.time() * 1000)
    job_status = "success"
    rows_processed = 0
    errors = []

    # 1. Sector rotation ranking — must run before the screener reads
    #    sector_ranks (ADR-34's latest-available-date join tolerates a
    #    stale sector_ranks row too, but a fresh one is the whole point
    #    of running this weekly). An empty result (insufficient SPY/sector
    #    history — signals/sector_rotation.py's own degrade path) is not an
    #    exception, but it means sector_ranks didn't actually get refreshed,
    #    so it's treated as partial too, not silent success.
    try:
        sector_result = sector_rotation.compute(today)
        rows_processed += len(sector_result)
        if not sector_result:
            job_status = "partial"
            errors.append("sector_rotation: no sectors ranked (insufficient data?)")
            logger.warning("Sector rotation: no sectors ranked for %s", today)
        else:
            logger.info("Sector rotation: ranked %d sectors", len(sector_result))
    except Exception as exc:
        job_status = "partial"
        errors.append(f"sector_rotation: {exc}")
        logger.exception("sector_rotation.compute failed: %s", exc)

    # 2. Macro regime scoring — independent of sector rotation and the
    #    screener; a failure here shouldn't block either.
    try:
        macro_result = macro_regime.compute(today)
        rows_processed += 1
        logger.info(
            "Macro regime: score=%s/%s -> %s",
            macro_result["regime_score"], macro_result["factors_used"], macro_result["regime"],
        )
    except Exception as exc:
        job_status = "partial"
        errors.append(f"macro_regime: {exc}")
        logger.exception("macro_regime.compute failed: %s", exc)

    # 3. Screener — growth_momentum profile, default (sp500) universe
    try:
        shortlist = screener.run(_SCREENER_PROFILE, today)
        rows_processed += len(shortlist)
        logger.info(
            "Screener (%s): shortlisted %d candidates", _SCREENER_PROFILE, len(shortlist),
        )
    except Exception as exc:
        job_status = "partial"
        errors.append(f"screener: {exc}")
        logger.exception("screener.run failed: %s", exc)

    # 4. Options chain snapshot — sp500 universe, independent of the
    #    sector/macro/screener chain above. rows_processed counts
    #    tickers_processed, not contracts_loaded, to stay consistent with
    #    every other step's entity-count convention (sectors ranked,
    #    shortlisted candidates, a flat 1 for macro) rather than raw DB
    #    rows written.
    #
    #    options_ingestion.refresh() has no as_of_date param and can't be
    #    given one: yfinance's .options/.option_chain() are live-quote
    #    APIs with no historical-chain endpoint, so there is no way to
    #    fetch "the options chain as it was on 2026-07-01" — only "right
    #    now". Threading `today` through anyway would mislabel live data
    #    as historical, which is worse than not running it. So this step
    #    only runs when `today` is the actual current date; a --date
    #    backfill/test run skips it with a clear reason instead of
    #    silently overwriting options_chains with live data under a
    #    job_log row tagged with a different, unrelated date.
    if today == date.today().isoformat():
        try:
            options_result = options_ingestion.refresh(universe=_OPTIONS_UNIVERSE, max_days_out=30)
            rows_processed += options_result["tickers_processed"]
            logger.info(
                "Options: tickers_processed=%d contracts_loaded=%d failed=%d",
                options_result["tickers_processed"], options_result["contracts_loaded"],
                len(options_result["failed"]),
            )
            if options_result["failed"]:
                job_status = "partial"
                errors.append(f"options_ingestion: {len(options_result['failed'])} tickers failed")
            elif options_result["tickers_processed"] == 0:
                job_status = "partial"
                errors.append("options_ingestion: no tickers processed (empty universe?)")
        except Exception as exc:
            job_status = "partial"
            errors.append(f"options_ingestion: {exc}")
            logger.exception("options_ingestion.refresh failed: %s", exc)
    else:
        logger.info(
            "Options: skipped — as_of_date=%s is not today, and options_ingestion has no "
            "historical-chain capability (yfinance is live-quote only)", today,
        )

    # 5. Automated snapshot — no AI theses (arch-design.md §4 step 8).
    #    Independent of step 4 (options): a snapshot failure shouldn't
    #    block options data from having been refreshed, and vice versa.
    #    Counts as a flat 1 in rows_processed, same convention macro uses
    #    (one entity: the snapshot file itself).
    try:
        snapshot_data = snapshot.build_snapshot_data(today)
        snapshot_path = snapshot.render(snapshot_data)
        rows_processed += 1
        logger.info("Snapshot written: %s", snapshot_path)
    except Exception as exc:
        job_status = "partial"
        errors.append(f"snapshot: {exc}")
        logger.exception("snapshot.render failed: %s", exc)

    error_message = "; ".join(errors) if errors else None

    duration_ms = int(time.time() * 1000) - start_ms
    connection.execute(
        """INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms, error_message)
           VALUES (?,?,?,?,?,?)""",
        ("weekly", today, job_status, rows_processed, duration_ms, error_message),
    )
    logger.info(
        "Weekly job complete: status=%s rows=%d duration=%.1fs",
        job_status, rows_processed, duration_ms / 1000,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Weekly sector rotation + macro regime + screener + options ingestion run."
    )
    parser.add_argument("--date", default=None, help="As-of date (YYYY-MM-DD, default: today)")
    args = parser.parse_args()

    try:
        run(as_of_date=args.date)
    except KeyboardInterrupt:
        logger.info("Interrupted.")
        sys.exit(1)
