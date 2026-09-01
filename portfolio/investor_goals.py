"""
Versioned goal tracking — every edit (amount, date, capital, or status)
inserts a new investor_goal_versions row, never overwrites (ADR-36).
horizon_years is always derived from target_date, never stored, so it's
always current (§18 PRD addendum, FR-005).
"""
from datetime import date, datetime

from db import connection

_VALID_STATUSES = ("active", "achieved", "abandoned")


def save_goal_version(
    profile_name: str,
    goal_name: str,
    target_amount: float,
    target_date: str,
    capital_allocated: float,
    status: str = "active",
) -> dict:
    """Insert a new version of profile_name's goal_name. Raises ValueError
    for a non-positive target_amount, negative capital_allocated, malformed
    target_date, or invalid status — before any write."""
    if target_amount <= 0:
        raise ValueError(f"target_amount must be positive, got {target_amount!r}")
    if capital_allocated < 0:
        raise ValueError(f"capital_allocated must be non-negative, got {capital_allocated!r}")
    if status not in _VALID_STATUSES:
        raise ValueError(f"Invalid status {status!r} — must be one of {_VALID_STATUSES}")
    try:
        datetime.strptime(target_date, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"target_date must be an ISO date (YYYY-MM-DD), got {target_date!r}")

    today = date.today().isoformat()
    cursor = connection.execute(
        """INSERT INTO investor_goal_versions
           (profile_name, goal_name, target_amount, target_date, capital_allocated, status, created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (profile_name, goal_name, target_amount, target_date, capital_allocated, status, today),
    )
    return {
        "id": cursor.lastrowid,
        "profile_name": profile_name,
        "goal_name": goal_name,
        "target_amount": target_amount,
        "target_date": target_date,
        "capital_allocated": capital_allocated,
        "status": status,
        "created_at": today,
    }


def get_latest_goal(profile_name: str, goal_name: str) -> dict | None:
    """Most recent version of profile_name's goal_name, or None."""
    row = connection.fetchone(
        """SELECT * FROM investor_goal_versions
           WHERE profile_name=? AND goal_name=? ORDER BY created_at DESC, id DESC LIMIT 1""",
        (profile_name, goal_name),
    )
    return dict(row) if row else None


def get_active_goals(profile_name: str) -> list[dict]:
    """Latest version of every goal under profile_name whose latest status
    is 'active'. A goal marked achieved/abandoned in its latest version is
    excluded, even though its earlier 'active' versions still exist in
    history."""
    goal_names = connection.fetchall(
        "SELECT DISTINCT goal_name FROM investor_goal_versions WHERE profile_name=?",
        (profile_name,),
    )
    active = []
    for r in goal_names:
        latest = get_latest_goal(profile_name, r["goal_name"])
        if latest and latest["status"] == "active":
            active.append(latest)
    return active


def horizon_years(target_date: str, as_of_date: str = None) -> float:
    """Years between as_of_date (default: today) and target_date, as a
    float (partial years included). Can be negative if target_date is
    already past."""
    today = as_of_date or date.today().isoformat()
    target = datetime.strptime(target_date, "%Y-%m-%d").date()
    as_of = datetime.strptime(today, "%Y-%m-%d").date()
    return (target - as_of).days / 365.25
