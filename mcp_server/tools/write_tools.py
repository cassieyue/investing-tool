"""
Write MCP tool handlers. store_thesis computes the signal hash
server-side (ADR-06/ADR-08 — never trusts a caller-supplied hash).
run_screener_now reuses the exact growth_momentum path jobs/weekly.py
already runs, on demand.
"""
from datetime import date as _date
from typing import Any

from ai import formatter, thesis
from db import connection
from mcp_server.tools import read_tools
from screener import screener


def _find_shortlist_row(ticker: str, as_of_date: str) -> dict | None:
    """Look up ticker in the materialized screener_runs shortlist for
    as_of_date. Guarantees the same dict (and therefore the same hash)
    reports/digest.py's _thesis_for will compute for this ticker, so a
    thesis stored via store_thesis is always findable by the digest --
    regardless of what has happened to live security_trend/financials
    data since the screener last ran."""
    shortlist = read_tools.get_screener_output(as_of_date)["shortlist"]
    for row in shortlist:
        if row["ticker"] == ticker:
            return row
    return None


def _assemble_row(ticker: str, as_of_date: str) -> dict | None:
    """Live-data fallback for tickers not on the materialized shortlist --
    a one-ticker JOIN shaped like screener._candidate_rows's, assembling
    the same shape ai.formatter.build_payload() expects. This is a
    deliberate approximation, not a claim of exact fidelity to the
    original: its security_trend subquery scopes MAX(date) per-ticker
    (WHERE ticker = s.ticker AND date <= ?), while
    screener._candidate_rows's scopes it globally (WHERE date <= ?, no
    ticker filter). For a shortlisted ticker the two coincide (it
    necessarily has a row at the global max date), but for a ticker NOT on
    the shortlist this per-ticker version can return a stale row the
    screener's own query would have seen as NULL. store_thesis only falls
    back to this path when the ticker isn't found via
    _find_shortlist_row, so the discrepancy only affects off-shortlist
    tickers -- an accepted tradeoff for the single-ticker fallback case."""
    row = connection.fetchone(
        """SELECT
               s.ticker, s.sector,
               st.above_50ma, st.above_200ma, st.ma_alignment, st.rsi,
               st.macd_signal, st.rs_vs_sector,
               f.ev_ebitda_ttm, f.revenue_growth_ttm,
               sr.rank AS sector_rank
           FROM securities s
           LEFT JOIN security_trend st ON st.ticker = s.ticker
                AND st.date = (SELECT MAX(date) FROM security_trend WHERE ticker = s.ticker AND date <= ?)
           LEFT JOIN financials f ON f.ticker = s.ticker AND f.period_type = 'ttm'
           LEFT JOIN sector_ranks sr ON sr.sector = s.sector
                AND sr.date = (SELECT MAX(date) FROM sector_ranks WHERE date <= ?)
           WHERE s.ticker = ?""",
        (as_of_date, as_of_date, ticker), read_only=True,
    )
    if row is None or row["above_50ma"] is None:
        return None
    result = dict(row)
    for col in ("above_50ma", "above_200ma", "ma_alignment"):
        if result.get(col) is not None:
            result[col] = bool(result[col])
    return result


def store_thesis(ticker: str, thesis_text: str, as_of_date: str = None) -> dict[str, Any]:
    as_of_date = as_of_date or _date.today().isoformat()
    row = _find_shortlist_row(ticker, as_of_date) or _assemble_row(ticker, as_of_date)
    if row is None:
        raise ValueError(
            f"No signal data for {ticker!r} as of {as_of_date} — "
            "has the pipeline run for this ticker?"
        )
    payload = formatter.build_payload(row)
    signal_hash = formatter.compute_hash(payload)
    cached = thesis.check_cache(ticker, signal_hash)
    if cached is not None:
        return {"ticker": ticker, "signal_hash": signal_hash, "cached": True, "thesis_text": cached}
    thesis.store(ticker, as_of_date, signal_hash, thesis_text)
    return {"ticker": ticker, "signal_hash": signal_hash, "cached": False, "thesis_text": thesis_text}


def run_screener_now(profile: str = "growth_momentum", as_of_date: str = None) -> dict[str, Any]:
    as_of_date = as_of_date or _date.today().isoformat()
    screener.run(profile, as_of_date)
    return read_tools.get_screener_output(as_of_date, profile)
