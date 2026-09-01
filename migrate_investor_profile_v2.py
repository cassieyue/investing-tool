"""
One-time migration: converts the old single-row investor_profile table
into Investor Profile v2's versioned model, then drops the old table.

Cassia's real sub-question answers were never collected under v1 (it only
ever asked for a self-picked risk_tolerance label), so this backfills a
reasonable one-time default for both surveys rather than fabricating false
precision (see pm/prd.md's Dependencies & Risks) -- re-take the real
questionnaire immediately after this runs to replace it with a genuine
scored version. The migrated goal's target_amount assumes a modest 7%/yr
growth target over the old horizon_years, since v1 never collected a real
target amount either -- update it with real numbers via
investor_goals.save_goal_version() once you know them.

Not scheduled -- run manually once:
    python3 -m migrate_investor_profile_v2
"""
import logging
from datetime import date, timedelta

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("migrate_investor_profile_v2")

from db import connection
from portfolio import investor_goals, investor_profile

# A moderate-ish default answer set, used only as a one-time backfill --
# see module docstring. Re-take the real questionnaire after migrating.
_DEFAULT_TOLERANCE_ANSWERS = {"q1": "B", "q2": "C", "q3": "B", "q4": "B"}
_DEFAULT_CAPACITY_ANSWERS = {
    "income_stability": "variable", "emergency_fund_months": "3-6",
    "dependents": "1-2", "debt_to_income": "15-35%",
}
_ASSUMED_ANNUAL_GROWTH = 0.07


def run() -> None:
    # Ensure the v2 tables exist before inserting into them. Task 1 only
    # updated db/schema.sql -- nothing applies that file to an already-
    # existing live database automatically (only setup.py's one-time run
    # and test fixtures call init_schema()). This call is idempotent and
    # safe to re-run (CREATE TABLE IF NOT EXISTS + column migrations).
    connection.init_schema()

    rows = connection.fetchall(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='investor_profile'"
    )
    if not rows:
        logger.info("No old investor_profile table found -- nothing to migrate.")
        return

    old_rows = connection.fetchall("SELECT * FROM investor_profile")
    for old in old_rows:
        name = old["name"]
        version = investor_profile.save_profile_version(
            name, _DEFAULT_TOLERANCE_ANSWERS, _DEFAULT_CAPACITY_ANSWERS,
            experience_level="some", investment_objective="growth",
        )
        logger.info(
            "Migrated profile %r -> effective_risk_score=%.1f (backfilled default answers -- re-take the real questionnaire)",
            name, version["effective_risk_score"],
        )

        target_date = (date.today() + timedelta(days=int(old["horizon_years"] * 365.25))).isoformat()
        target_amount = old["capital"] * ((1 + _ASSUMED_ANNUAL_GROWTH) ** old["horizon_years"])
        investor_goals.save_goal_version(
            name, "general", target_amount=target_amount, target_date=target_date,
            capital_allocated=old["capital"],
        )
        logger.info(
            "Created goal 'general' for %r: capital=$%.2f, target=$%.2f by %s (assumed %.0f%%/yr growth -- update with real numbers)",
            name, old["capital"], target_amount, target_date, _ASSUMED_ANNUAL_GROWTH * 100,
        )

    connection.execute("DROP TABLE investor_profile")
    logger.info("Dropped old investor_profile table. Migration complete.")


if __name__ == "__main__":
    run()
