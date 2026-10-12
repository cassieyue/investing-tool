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
SEARCH_LIMIT = 25
DEFAULT_DAYS = 252
MAX_DAYS = 1260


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
    if parts == ["tickers"]:
        return search(_param(params, "q"))
    if len(parts) == 2 and parts[0] == "tickers":
        return ticker_detail(parts[1])
    if len(parts) == 3 and parts[0] == "tickers" and parts[2] == "prices":
        return prices(parts[1], _param(params, "days"))
    if parts == ["positions"]:
        return positions()
    raise ApiError(404, f"not found: {path}")


def _param(params: dict[str, list[str]], name: str) -> str | None:
    values = params.get(name)
    return values[0] if values else None


def _ticker(raw: str) -> str:
    """Upper-case and validate a ticker from the URL; must exist in securities."""
    ticker = raw.upper()
    if not TICKER_RE.match(ticker):
        raise ApiError(400, f"invalid ticker: {raw}")
    row = connection.fetchone("SELECT 1 FROM securities WHERE ticker = ?", (ticker,), read_only=True)
    if not row:
        raise ApiError(404, f"unknown ticker: {ticker}")
    return ticker


def _days(raw: str | None) -> int:
    if raw is None:
        return DEFAULT_DAYS
    try:
        days = int(raw)
    except ValueError:
        days = 0
    if not 1 <= days <= MAX_DAYS:
        raise ApiError(400, f"days must be an integer from 1 to {MAX_DAYS}")
    return days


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


def search(q: str | None) -> list[dict[str, Any]]:
    """Active securities whose ticker starts with, or name contains, q.
    Exact ticker first, then ticker-prefix matches, then name matches."""
    q = (q or "").strip()
    if not q:
        return []
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    prefix = escaped.upper() + "%"
    rows = connection.fetchall(
        r"""SELECT ticker, name, sector, security_type FROM securities
            WHERE active = 1 AND (ticker LIKE ? ESCAPE '\' OR name LIKE ? ESCAPE '\')
            ORDER BY CASE WHEN ticker = ? THEN 0 WHEN ticker LIKE ? ESCAPE '\' THEN 1 ELSE 2 END, ticker
            LIMIT ?""",
        (prefix, f"%{escaped}%", q.upper(), prefix, SEARCH_LIMIT),
        read_only=True,
    )
    return [dict(r) for r in rows]


def ticker_detail(raw: str) -> dict[str, Any]:
    ticker = _ticker(raw)
    sec = connection.fetchone(
        "SELECT ticker, name, sector, industry, security_type, market_cap FROM securities WHERE ticker = ?",
        (ticker,), read_only=True,
    )
    thesis = connection.fetchone(
        "SELECT date, thesis_text FROM theses WHERE ticker = ? ORDER BY date DESC LIMIT 1",
        (ticker,), read_only=True,
    )
    return {
        **dict(sec),
        "signals": read_tools.get_signals(ticker) or None,
        "financials": read_tools.get_financials(ticker) or None,
        "thesis": dict(thesis) if thesis else None,
    }


def prices(raw: str, days_raw: str | None) -> list[dict[str, Any]]:
    ticker = _ticker(raw)
    days = _days(days_raw)
    return [
        {"date": r["date"], "close": r["close"] if r["close"] is not None else r["adj_close"]}
        for r in read_tools.get_prices(ticker, days)
    ]


def positions() -> dict[str, Any]:
    """Open positions grouped by allocation, each priced at its latest close.
    A position with no price rows has null price fields and counts at entry
    value in its allocation's market_value."""
    rows = connection.fetchall(
        """SELECT p.allocation_name, p.ticker, p.target_weight, p.entry_date, p.entry_price,
                  p.shares, p.dollar_amount, p.stop_loss_price, p.rebalance_band_pct, p.status,
                  (SELECT COALESCE(close, adj_close) FROM prices WHERE ticker = p.ticker ORDER BY date DESC LIMIT 1) AS last_close,
                  (SELECT date FROM prices WHERE ticker = p.ticker ORDER BY date DESC LIMIT 1) AS last_date
           FROM portfolio_positions p
           WHERE p.status = 'open'
           ORDER BY p.allocation_name, p.target_weight DESC, p.ticker""",
        read_only=True,
    )
    allocations: dict[str, dict[str, Any]] = {}
    for r in rows:
        alloc = allocations.setdefault(
            r["allocation_name"],
            {"name": r["allocation_name"], "positions": [], "cost_basis": 0.0, "market_value": 0.0},
        )
        last = r["last_close"]
        alloc["positions"].append({
            "ticker": r["ticker"],
            "target_weight": r["target_weight"],
            "entry_date": r["entry_date"],
            "entry_price": r["entry_price"],
            "shares": r["shares"],
            "last_close": last,
            "last_date": r["last_date"],
            "pnl_pct": last / r["entry_price"] - 1 if last is not None and r["entry_price"] else None,
            "stop_loss_price": r["stop_loss_price"],
            "pct_to_stop": last / r["stop_loss_price"] - 1 if last is not None and r["stop_loss_price"] else None,
            "rebalance_band_pct": r["rebalance_band_pct"],
            "status": r["status"],
        })
        alloc["cost_basis"] += r["dollar_amount"]
        alloc["market_value"] += r["shares"] * (last if last is not None else r["entry_price"])
    for alloc in allocations.values():
        basis = alloc["cost_basis"]
        alloc["pnl_pct"] = alloc["market_value"] / basis - 1 if basis else None
    return {"allocations": list(allocations.values())}
