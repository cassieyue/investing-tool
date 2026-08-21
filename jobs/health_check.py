"""
Staleness alerting — checks job_log for jobs that haven't run recently and
weren't just skipped because the laptop was asleep (launchd's StartCalendarInterval
already self-heals that case on wake, per ADR-11 in dev/arch-design.md).

Scheduled daily Mon-Fri, 7:00 PM ET (30 min after nightly) — see
scheduler/health_check.plist. Writes to the existing `alerts` table; no new
table needed.
"""
import logging
import sys
from datetime import date

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("health_check")

from db import connection

# job_name -> max days a successful run can be stale before it's worth flagging
_EXPECTED_CADENCE = {
    "nightly": 2,
    "weekly": 8,
    "monthly": 35,
}


def run() -> list[str]:
    today = date.today().isoformat()
    flagged = []

    for job_name, max_stale_days in _EXPECTED_CADENCE.items():
        row = connection.fetchone(
            "SELECT MAX(run_date) AS last_run FROM job_log WHERE job_name=? AND status IN ('success','partial')",
            (job_name,),
        )
        last_run = row["last_run"] if row else None

        if last_run is None:
            days_stale = None
        else:
            days_stale = (date.today() - date.fromisoformat(last_run)).days

        if last_run is None or days_stale > max_stale_days:
            message = (
                f"{job_name}: never run successfully" if last_run is None
                else f"{job_name}: last successful run {last_run} ({days_stale}d ago), exceeds {max_stale_days}d threshold"
            )
            connection.execute(
                "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,NULL,?,?,0)",
                (today, "pipeline_stale", message),
            )
            logger.warning(message)
            flagged.append(job_name)
        else:
            logger.info("%s: OK (last run %s, %dd ago)", job_name, last_run, days_stale)

    if not flagged:
        logger.info("health_check: all jobs within expected cadence")

    return flagged


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        logger.info("Interrupted.")
        sys.exit(1)
