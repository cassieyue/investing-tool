"""
Security universe management.
Populates securities + security_universe_tags on first run; refreshes monthly.
Source: FMP /v3/sp500_constituent (primary) or Wikipedia fallback via pandas.
"""
import logging
from datetime import date

import requests

import config
from db import connection

logger = logging.getLogger(__name__)

_FMP_BASE = "https://financialmodelingprep.com/api"


def load_sp500() -> list[dict]:
    """
    Fetch current S&P 500 constituents.
    Returns list of {ticker, name, exchange, sector, industry}.
    Normalises BRK.B → BRK-B for yfinance compatibility.
    Falls back to Wikipedia via pandas if FMP key is missing.
    """
    if config.FMP_API_KEY:
        try:
            resp = requests.get(
                f"{_FMP_BASE}/v3/sp500_constituent",
                params={"apikey": config.FMP_API_KEY},
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list) and data:
                return [_normalise_fmp_row(r) for r in data]
        except Exception as exc:
            logger.warning("FMP sp500 fetch failed: %s — falling back to Wikipedia", exc)

    return _load_sp500_wikipedia()


def _load_sp500_wikipedia() -> list[dict]:
    import io
    import pandas as pd
    # pandas' default urllib User-Agent is blocked by Wikipedia — use requests instead
    resp = requests.get(
        "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
        headers={"User-Agent": "Mozilla/5.0 (compatible; investing-tool/1.0)"},
        timeout=30,
    )
    resp.raise_for_status()
    tables = pd.read_html(io.StringIO(resp.text))
    df = tables[0]
    rows = []
    for _, row in df.iterrows():
        ticker = str(row.get("Symbol", "")).replace(".", "-").strip()
        if not ticker:
            continue
        rows.append({
            "ticker": ticker,
            "name": str(row.get("Security", "")),
            "exchange": str(row.get("Headquarters Location", "")),
            "sector": str(row.get("GICS Sector", "")),
            "industry": str(row.get("GICS Sub-Industry", "")),
        })
    return rows


def _normalise_fmp_row(row: dict) -> dict:
    return {
        "ticker": row.get("symbol", "").replace(".", "-").strip(),
        "name": row.get("name", ""),
        "exchange": row.get("exchangeShortName", ""),
        "sector": row.get("sector", ""),
        "industry": row.get("subSector", ""),
    }


def refresh(universe: str = "sp500") -> dict:
    """
    Upsert current constituents into securities + security_universe_tags.
    Marks delistings as active=0. Also loads sector ETFs and macro instruments.
    Returns {added, removed, unchanged}.
    """
    today = date.today().isoformat()
    constituents = load_sp500()
    current_tickers = {r["ticker"] for r in constituents}

    # Track changes
    added = removed = unchanged = 0

    conn = connection.get_connection()
    try:
        for row in constituents:
            ticker = row["ticker"]
            existing = conn.execute(
                "SELECT ticker, active FROM securities WHERE ticker = ?", (ticker,)
            ).fetchone()

            if existing:
                conn.execute(
                    """UPDATE securities
                       SET name=?, exchange=?, sector=?, industry=?,
                           security_type='equity', active=1, updated_at=?
                       WHERE ticker=?""",
                    (row["name"], row["exchange"], row["sector"], row["industry"], today, ticker),
                )
                if existing["active"] == 0:
                    added += 1  # re-added after delisting
                else:
                    unchanged += 1
            else:
                conn.execute(
                    """INSERT INTO securities
                       (ticker, name, exchange, sector, industry,
                        security_type, active, created_at, updated_at)
                       VALUES (?,?,?,?,?,'equity',1,?,?)""",
                    (ticker, row["name"], row["exchange"], row["sector"],
                     row["industry"], today, today),
                )
                added += 1

            conn.execute(
                """INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date)
                   VALUES (?,?,?)""",
                (ticker, universe, today),
            )

        # Detect removals: in DB with this tag but absent from current fetch
        db_tickers = {
            r[0] for r in conn.execute(
                "SELECT s.ticker FROM securities s "
                "JOIN security_universe_tags t ON s.ticker = t.ticker "
                "WHERE t.tag = ? AND s.active = 1",
                (universe,),
            ).fetchall()
        }
        for gone in db_tickers - current_tickers:
            conn.execute(
                "UPDATE securities SET active=0, updated_at=? WHERE ticker=?",
                (today, gone),
            )
            removed += 1
            logger.info("Marked %s as inactive (removed from %s)", gone, universe)

        # Load sector ETFs
        for sector, etf_ticker in config.SECTOR_ETFS.items():
            _upsert_instrument(conn, etf_ticker, f"{sector} ETF", "etf", today)
            conn.execute(
                "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) VALUES (?,?,?)",
                (etf_ticker, "etf", today),
            )

        # Load macro instruments
        for label, macro_ticker in config.MACRO_INSTRUMENTS.items():
            _upsert_instrument(conn, macro_ticker, label.upper(), "etf", today)
            conn.execute(
                "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) VALUES (?,?,?)",
                (macro_ticker, "macro", today),
            )

        # Load index benchmarks
        for label, index_ticker in config.INDEX_BENCHMARKS.items():
            _upsert_instrument(conn, index_ticker, label.upper(), "etf", today)
            conn.execute(
                "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) VALUES (?,?,?)",
                (index_ticker, "index", today),
            )

        conn.commit()
    finally:
        conn.close()

    logger.info("security_master.refresh: added=%d removed=%d unchanged=%d", added, removed, unchanged)
    return {"added": added, "removed": removed, "unchanged": unchanged}


def _upsert_instrument(conn, ticker: str, name: str, security_type: str, today: str) -> None:
    existing = conn.execute("SELECT ticker FROM securities WHERE ticker=?", (ticker,)).fetchone()
    if existing:
        conn.execute(
            "UPDATE securities SET name=?, security_type=?, active=1, updated_at=? WHERE ticker=?",
            (name, security_type, today, ticker),
        )
    else:
        conn.execute(
            """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
               VALUES (?,?,?,1,?,?)""",
            (ticker, name, security_type, today, today),
        )


def get_active_tickers(universe: str = "sp500", security_type: str = None) -> list[str]:
    """
    Return list of active ticker strings for a given universe tag.
    Optionally filter by security_type (equity / etf).
    """
    if security_type:
        rows = connection.fetchall(
            """SELECT s.ticker FROM securities s
               JOIN security_universe_tags t ON s.ticker = t.ticker
               WHERE t.tag = ? AND s.active = 1 AND s.security_type = ?
               ORDER BY s.ticker""",
            (universe, security_type),
        )
    else:
        rows = connection.fetchall(
            """SELECT s.ticker FROM securities s
               JOIN security_universe_tags t ON s.ticker = t.ticker
               WHERE t.tag = ? AND s.active = 1
               ORDER BY s.ticker""",
            (universe,),
        )
    return [r["ticker"] for r in rows]
