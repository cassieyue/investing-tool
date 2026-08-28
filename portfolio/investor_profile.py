"""
Persists the questionnaire answers (capital, risk tolerance, horizon) so
they don't need to be re-entered every time recommend_portfolio() is
called. Single-user tool — "default" is used when no name is given, but
named profiles are supported for free (e.g. separate profiles for
different goals or accounts).
"""
from datetime import date

from db import connection

_VALID_RISK_TOLERANCES = ("conservative", "moderate", "aggressive")


def save_profile(capital: float, risk_tolerance: str, horizon_years: int, name: str = "default") -> None:
    """
    Save (or overwrite) an investor profile under name.
    Raises ValueError for an invalid risk_tolerance or a non-positive
    capital/horizon_years — before any write.
    """
    if risk_tolerance not in _VALID_RISK_TOLERANCES:
        raise ValueError(f"Invalid risk_tolerance {risk_tolerance!r} — must be one of {_VALID_RISK_TOLERANCES}")
    if capital <= 0:
        raise ValueError(f"capital must be positive, got {capital!r}")
    if horizon_years <= 0:
        raise ValueError(f"horizon_years must be positive, got {horizon_years!r}")

    connection.execute(
        """INSERT INTO investor_profile (name, capital, risk_tolerance, horizon_years, updated_at)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(name) DO UPDATE SET
               capital = excluded.capital,
               risk_tolerance = excluded.risk_tolerance,
               horizon_years = excluded.horizon_years,
               updated_at = excluded.updated_at""",
        (name, capital, risk_tolerance, horizon_years, date.today().isoformat()),
    )


def get_profile(name: str = "default") -> dict | None:
    """Returns {capital, risk_tolerance, horizon_years, updated_at}, or None if no profile is saved under name."""
    row = connection.fetchone(
        "SELECT capital, risk_tolerance, horizon_years, updated_at FROM investor_profile WHERE name=?",
        (name,),
    )
    return dict(row) if row else None
