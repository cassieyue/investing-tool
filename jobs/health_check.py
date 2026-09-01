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
from portfolio import investor_goals, investor_profile

# job_name -> max days a successful run can be stale before it's worth flagging
_EXPECTED_CADENCE = {
    "nightly": 2,
    "weekly": 8,
    "monthly": 35,
}

_PROFILE_REVIEW_MONTHS = 12
_GOAL_APPROACHING_MAX_MONTHS = 24  # flag if within this many months of the target date
_MARKET_SHOCK_THRESHOLD = 0.15  # absolute swing in trailing-13w SPY return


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

    try:
        flagged.extend(_check_investor_profiles())
    except Exception as exc:
        logger.warning("Investor profile staleness check failed (tables not migrated yet?): %s", exc)

    if not flagged:
        logger.info("health_check: all jobs within expected cadence")

    return flagged


def _check_investor_profiles() -> list[str]:
    """Staleness checks across every managed account (ADR-40/ADR-41):
    calendar (profile_review_due), goal-proximity (goal_approaching), and
    market-shock (market_shock_review_suggested). Writes to the existing
    alerts table; never modifies profile/goal data."""
    flagged = []
    today = date.today()
    today_iso = today.isoformat()
    current_spy_return = investor_profile._trailing_spy_return(today_iso)

    for name in investor_profile.list_profile_names():
        latest = investor_profile.get_latest_profile_version(name)
        if latest is None:
            continue

        scored_on = date.fromisoformat(latest["created_at"])
        months_stale = (today - scored_on).days / 30.44
        if months_stale >= _PROFILE_REVIEW_MONTHS:
            message = f"{name}: risk profile last scored {latest['created_at']} ({months_stale:.0f} months ago)"
            flagged.append(f"profile_review_due: {message}")
            _log_alert("profile_review_due", message)

        for goal in investor_goals.get_active_goals(name):
            horizon = investor_goals.horizon_years(goal["target_date"], today_iso)
            horizon_months = horizon * 12
            if 0 <= horizon_months <= _GOAL_APPROACHING_MAX_MONTHS:
                message = f"{name}: goal {goal['goal_name']!r} targets {goal['target_date']} ({horizon_months:.0f} months away)"
                flagged.append(f"goal_approaching: {message}")
                _log_alert("goal_approaching", message)

        stored_context = latest.get("market_context")
        if stored_context is not None and current_spy_return is not None:
            if abs(current_spy_return - stored_context) > _MARKET_SHOCK_THRESHOLD:
                message = (
                    f"{name}: SPY trailing-13w return moved from {stored_context:.1%} "
                    f"(at last scoring) to {current_spy_return:.1%} -- consider revisiting"
                )
                flagged.append(f"market_shock_review_suggested: {message}")
                _log_alert("market_shock_review_suggested", message)

    return flagged


def _log_alert(alert_type: str, message: str) -> None:
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,NULL,?,?,0)",
        (date.today().isoformat(), alert_type, message),
    )


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        logger.info("Interrupted.")
        sys.exit(1)
