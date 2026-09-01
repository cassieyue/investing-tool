"""
Versioned investor risk profile — every re-scoring inserts a new row into
investor_profile_versions, never overwrites (ADR-36). Combines
risk_questionnaire's tolerance/capacity scoring with cross-version
smoothing (ADR-35). Multiple independent accounts are supported for free
via the `name` parameter (ADR-41) — e.g. "cassia-default", "parents-jean" —
with no access-control layer, since there is only ever one operator.
"""
import json
from datetime import date, datetime

from db import connection
from portfolio import risk_questionnaire


def save_profile_version(
    name: str,
    tolerance_answers: dict,
    capacity_answers: dict,
    experience_level: str,
    investment_objective: str,
    as_of_date: str = None,
) -> dict:
    """
    Score tolerance_answers/capacity_answers, combine + smooth against
    name's prior version (if any), and insert a new investor_profile_versions
    row. Raises ValueError (via risk_questionnaire) for malformed answers,
    before any write. Returns the full saved row as a dict, including its id.
    """
    if experience_level not in risk_questionnaire.EXPERIENCE_LEVELS:
        raise ValueError(
            f"Invalid experience_level {experience_level!r} — must be one of "
            f"{risk_questionnaire.EXPERIENCE_LEVELS}"
        )
    if investment_objective not in risk_questionnaire.INVESTMENT_OBJECTIVES:
        raise ValueError(
            f"Invalid investment_objective {investment_objective!r} — must be one of "
            f"{risk_questionnaire.INVESTMENT_OBJECTIVES}"
        )
    if as_of_date is not None:
        try:
            datetime.strptime(as_of_date, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"as_of_date must be an ISO date (YYYY-MM-DD), got {as_of_date!r}")

    tolerance_result = risk_questionnaire.score_tolerance(tolerance_answers)
    capacity_score = risk_questionnaire.score_capacity(capacity_answers)

    prior = get_latest_profile_version(name)
    prior_effective = prior["effective_risk_score"] if prior else None

    combined = risk_questionnaire.combine_scores(
        tolerance_result["score"], capacity_score, prior_effective,
    )

    today = as_of_date or date.today().isoformat()
    market_context = _trailing_spy_return(today)
    answers_json = json.dumps({
        "tolerance_answers": tolerance_answers,
        "capacity_answers": capacity_answers,
        "investment_objective": investment_objective,
        "consistency_divergence": tolerance_result["consistency_divergence"],
    })

    cursor = connection.execute(
        """INSERT INTO investor_profile_versions
           (name, tolerance_score, capacity_score, effective_risk_score, bound_by,
            experience_level, answers_json, market_context, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (name, tolerance_result["score"], capacity_score, combined["effective_risk_score"],
         combined["bound_by"], experience_level, answers_json, market_context, today),
    )

    return {
        "id": cursor.lastrowid,
        "name": name,
        "tolerance_score": tolerance_result["score"],
        "capacity_score": capacity_score,
        "raw_effective": combined["raw_effective"],
        "effective_risk_score": combined["effective_risk_score"],
        "bound_by": combined["bound_by"],
        "experience_level": experience_level,
        "market_context": market_context,
        "created_at": today,
    }


def get_latest_profile_version(name: str = "default") -> dict | None:
    """Returns the most recent investor_profile_versions row for name, or
    None if no version has ever been saved under that name."""
    row = connection.fetchone(
        """SELECT * FROM investor_profile_versions
           WHERE name=? ORDER BY created_at DESC, id DESC LIMIT 1""",
        (name,),
    )
    return dict(row) if row else None


def get_profile_history(name: str = "default") -> list[dict]:
    """All versions for name, oldest to newest."""
    rows = connection.fetchall(
        "SELECT * FROM investor_profile_versions WHERE name=? ORDER BY created_at ASC, id ASC",
        (name,),
    )
    return [dict(r) for r in rows]


def list_profile_names() -> list[str]:
    """All distinct account names that have at least one saved version."""
    rows = connection.fetchall("SELECT DISTINCT name FROM investor_profile_versions")
    return [r["name"] for r in rows]


def _trailing_spy_return(as_of_date: str) -> float | None:
    """Trailing 13-week (config.RS_WINDOWS convention, ~90 calendar days)
    SPY return as a decimal fraction, for market-context snapshotting.
    Returns None if there isn't enough SPY history yet."""
    import config
    lookback = config.RS_WINDOWS["13w"]
    rows = connection.fetchall(
        "SELECT adj_close FROM prices WHERE ticker='SPY' AND date<=? ORDER BY date DESC LIMIT ?",
        (as_of_date, lookback + 1),
    )
    if len(rows) < lookback + 1:
        return None
    prices = [r["adj_close"] for r in rows]
    return (prices[0] - prices[-1]) / prices[-1]
