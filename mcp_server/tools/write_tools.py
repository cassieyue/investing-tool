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


def _assemble_row(ticker: str, as_of_date: str) -> dict | None:
    """One-ticker version of screener._candidate_rows's JOIN — assembles
    the same shape ai.formatter.build_payload() expects."""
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
    row = _assemble_row(ticker, as_of_date)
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
