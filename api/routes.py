"""
Read-only JSON routes for the iOS app (docs/superpowers/specs/2026-10-10-ios-app-design.md).
Pure functions — api/server.py does the HTTP. Every query is read-only
(ADR-08), reusing mcp_server/tools/read_tools.py where a reader exists.
"""
import re
from typing import Any
from urllib.parse import parse_qs

from db import connection
from mcp_server.tools import read_tools

TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
TOP_SECTORS = 5


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def handle(method: str, path: str, query: str) -> tuple[int, Any]:
    """Entry point: one request in, (HTTP status, JSON-able body) out."""
    if method != "GET":
        return 405, {"error": f"method not allowed: {method}"}
    try:
        return 200, _dispatch(path, parse_qs(query))
    except ApiError as e:
        return e.status, {"error": e.message}
    except Exception as e:  # database errors and anything unexpected
        return 500, {"error": str(e)}


def _dispatch(path: str, params: dict[str, list[str]]) -> Any:
    parts = [p for p in path.split("/") if p]
    if parts == ["health"]:
        return {"ok": True}
    if parts == ["market"]:
        return market()
    raise ApiError(404, f"not found: {path}")


def market() -> dict[str, Any]:
    macro = read_tools.get_macro_regime()
    sectors = read_tools.get_sector_rankings()
    screener = read_tools.get_screener_output()
    jobs = connection.fetchall(
        """SELECT job_name, run_date, status FROM job_log
           WHERE id IN (SELECT MAX(id) FROM job_log GROUP BY job_name)
           ORDER BY job_name""",
        read_only=True,
    )
    alerts = connection.fetchone(
        "SELECT COUNT(*) AS n FROM alerts WHERE delivered = 0", read_only=True,
    )
    return {
        "macro": macro or None,
        "sectors": [
            {"sector": s["sector"], "rank": s["rank"], "rank_change": s["rank_change"],
             "composite_score": s["composite_score"]}
            for s in sectors[:TOP_SECTORS]
        ],
        "sector_date": sectors[0]["date"] if sectors else None,
        "screener": {
            "profile": screener["profile"],
            "run_date": screener["run_date"],
            "shortlist": [
                {"ticker": r["ticker"], "composite_score": r.get("composite_score")}
                for r in screener["shortlist"]
            ],
        },
        "jobs": [dict(j) for j in jobs],
        "undelivered_alerts": alerts["n"],
    }
