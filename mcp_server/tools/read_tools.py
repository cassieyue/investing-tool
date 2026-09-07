"""
Read-only MCP tool handlers (ADR-08). Every handler opens a read-only
SQLite connection via db.connection's read_only=True param — WAL mode
lets these run concurrently with the pipeline's writes.
"""
import json
from datetime import date as _date
from typing import Any

from db import connection


def get_macro_regime(as_of_date: str = None) -> dict[str, Any]:
    """Latest macro_signals row on or before as_of_date (default: today)."""
    as_of_date = as_of_date or _date.today().isoformat()
    row = connection.fetchone(
        "SELECT * FROM macro_signals WHERE date <= ? ORDER BY date DESC LIMIT 1",
        (as_of_date,), read_only=True,
    )
    return dict(row) if row else {}


def get_sector_rankings(as_of_date: str = None) -> list[dict[str, Any]]:
    """All sector_ranks rows for the latest date on or before as_of_date."""
    as_of_date = as_of_date or _date.today().isoformat()
    rows = connection.fetchall(
        """SELECT * FROM sector_ranks
           WHERE date = (SELECT MAX(date) FROM sector_ranks WHERE date <= ?)
           ORDER BY rank""",
        (as_of_date,), read_only=True,
    )
    return [dict(r) for r in rows]


def get_screener_output(as_of_date: str = None, profile: str = "growth_momentum") -> dict[str, Any]:
    """Materialized screener_runs row: shortlist + computed_at. Never
    re-runs the screener — that's run_screener_now's job (write_tools.py)."""
    as_of_date = as_of_date or _date.today().isoformat()
    row = connection.fetchone(
        """SELECT * FROM screener_runs
           WHERE profile = ? AND run_date <= ?
           ORDER BY run_date DESC LIMIT 1""",
        (profile, as_of_date), read_only=True,
    )
    if not row:
        return {"profile": profile, "run_date": None, "shortlist": [], "computed_at": None}
    return {
        "profile": row["profile"],
        "run_date": row["run_date"],
        "shortlist": json.loads(row["shortlist_json"]),
        "computed_at": row["computed_at"],
    }


def get_signals(ticker: str, as_of_date: str = None) -> dict[str, Any]:
    """Latest security_trend row for ticker on or before as_of_date."""
    as_of_date = as_of_date or _date.today().isoformat()
    row = connection.fetchone(
        """SELECT * FROM security_trend WHERE ticker = ? AND date <= ?
           ORDER BY date DESC LIMIT 1""",
        (ticker, as_of_date), read_only=True,
    )
    return dict(row) if row else {}


def get_financials(ticker: str) -> dict[str, Any]:
    """Latest TTM financials row for ticker (financials retains one TTM
    row per ticker — no history, see screener.py's own known-limitation note)."""
    row = connection.fetchone(
        "SELECT * FROM financials WHERE ticker = ? AND period_type = 'ttm'",
        (ticker,), read_only=True,
    )
    return dict(row) if row else {}


def get_prices(ticker: str, limit: int = 252) -> list[dict[str, Any]]:
    """Most recent `limit` daily price rows for ticker, oldest first."""
    rows = connection.fetchall(
        "SELECT * FROM prices WHERE ticker = ? ORDER BY date DESC LIMIT ?",
        (ticker, limit), read_only=True,
    )
    return [dict(r) for r in reversed(rows)]


def get_active_recommendations() -> list[dict[str, Any]]:
    """Open recommendations (exit_date IS NULL). Empty until
    tracking/performance.py exists (Week 9-10) — that's expected, not a bug."""
    rows = connection.fetchall(
        "SELECT * FROM recommendations WHERE exit_date IS NULL ORDER BY entry_date DESC",
        read_only=True,
    )
    return [dict(r) for r in rows]


_ALERT_DISPLAY_LIMIT = 50


def get_pipeline_health() -> dict[str, Any]:
    """Undelivered alerts (capped + summarized) + last 7 job_log rows, per
    arch-design.md §4. The live DB's undelivered-alerts backlog can be in
    the thousands (a known, documented, deliberately-deferred condition --
    see project memory) -- returning all of them unbounded would blow past
    any reasonable context/response size, so this returns a total count, a
    per-type breakdown, and only the _ALERT_DISPLAY_LIMIT most recent rows
    for display. Callers that need the full set should query the alerts
    table directly."""
    all_alerts = connection.fetchall(
        "SELECT * FROM alerts WHERE delivered = 0 ORDER BY date DESC",
        read_only=True,
    )
    by_type: dict[str, int] = {}
    for a in all_alerts:
        by_type[a["alert_type"]] = by_type.get(a["alert_type"], 0) + 1
    jobs = connection.fetchall(
        "SELECT * FROM job_log ORDER BY id DESC LIMIT 7",
        read_only=True,
    )
    return {
        "undelivered_alert_count": len(all_alerts),
        "undelivered_alerts_by_type": by_type,
        "undelivered_alerts": [dict(r) for r in all_alerts[:_ALERT_DISPLAY_LIMIT]],
        "recent_jobs": [dict(r) for r in jobs],
    }
