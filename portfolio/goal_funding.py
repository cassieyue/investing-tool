"""
Required-risk reconciliation (ADR-39): given a goal's target amount, target
date, and allocated capital, computes the single fixed annual return that
would compound the capital to the target by that date (a deterministic
compound-growth solve, NOT a Monte Carlo simulation -- see pm/prd.md's
Non-Goals), compares it against the risky portfolio's estimated expected
return, and persists the result to goal_funding_checks, referencing the
exact profile version and goal version it was computed against.
"""
from datetime import date

from db import connection
from portfolio import investor_goals


def check_goal_funding(
    profile_version: dict,
    goal_version: dict,
    supported_return: float | None,
    as_of_date: str = None,
) -> dict:
    """
    profile_version/goal_version: dicts as returned by
    investor_profile.get_latest_profile_version() / investor_goals.get_latest_goal()
    (must include "id"). supported_return: the risky portfolio's
    expected_return at the profile's risk score (None if the optimizer
    found no valid solution -- treated as 0.0 supported growth).
    Returns {"implied_required_return": float | None, "supported_return": float,
    "is_underfunded": bool, "warning": str | None} and persists a row to
    goal_funding_checks.
    """
    if profile_version["name"] != goal_version["profile_name"]:
        raise ValueError(
            f"profile_version name {profile_version['name']!r} does not match "
            f"goal_version's profile_name {goal_version['profile_name']!r}"
        )

    today = as_of_date or date.today().isoformat()
    supported = supported_return if supported_return is not None else 0.0

    horizon = investor_goals.horizon_years(goal_version["target_date"], today)
    capital = goal_version["capital_allocated"]

    if capital <= 0:
        implied_required_return = None
        is_underfunded = True
        warning = (
            f"Goal {goal_version['goal_name']!r} has no capital allocated -- "
            f"it cannot be funded at all until capital is assigned to it."
        )
    elif horizon <= 0:
        implied_required_return = None
        is_underfunded = goal_version["target_amount"] > capital
        warning = (
            f"Goal {goal_version['goal_name']!r}'s target date has already passed."
            if is_underfunded else None
        )
    else:
        try:
            implied_required_return = (goal_version["target_amount"] / capital) ** (1 / horizon) - 1
        except OverflowError:
            # A goal due almost immediately (horizon near zero) with capital
            # far below its target raises 1/horizon to an exponent large
            # enough that float exponentiation overflows. The goal is
            # unfundable in the time available either way, so treat it as
            # infinitely underfunded rather than crashing the recommendation.
            implied_required_return = float("inf")
        is_underfunded = implied_required_return > supported
        warning = (
            f"Goal {goal_version['goal_name']!r} needs an estimated "
            f"{implied_required_return:.1%} annual return to reach "
            f"${goal_version['target_amount']:,.0f} by {goal_version['target_date']}, "
            f"but the current risk profile supports an estimated {supported:.1%}. "
            f"Consider saving more, extending the timeline, or accepting the shortfall risk."
            if is_underfunded else None
        )

    connection.execute(
        """INSERT INTO goal_funding_checks
           (profile_name, goal_name, profile_version_id, goal_version_id, as_of_date,
            implied_required_return, supported_return, is_underfunded, warning, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (goal_version["profile_name"], goal_version["goal_name"],
         profile_version["id"], goal_version["id"], today,
         implied_required_return, supported, int(is_underfunded), warning,
         date.today().isoformat()),
    )

    return {
        "implied_required_return": implied_required_return,
        "supported_return": supported,
        "is_underfunded": is_underfunded,
        "warning": warning,
    }
