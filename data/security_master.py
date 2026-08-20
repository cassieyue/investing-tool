"""
Security universe management.
Populates securities + security_universe_tags on first run; refreshes monthly.

Supported universes:
  sp500       — FMP /v3/sp500_constituent (primary) or Wikipedia fallback
  russell1000 — iShares IWB ETF holdings CSV (BlackRock, free, no API key)
  russell3000 — iShares IWV ETF holdings CSV (BlackRock, free, no API key)
"""
import io
import logging
from datetime import date

import pandas as pd
import requests

import config
from db import connection

logger = logging.getLogger(__name__)

_FMP_BASE = "https://financialmodelingprep.com/api"

# iShares ETF holdings CSV URLs (BlackRock publishes daily, no auth required).
# BlackRock retired the old /<id>.ajax?fileType=csv links; holdings now come
# from this document API, keyed by portfolioId (not the ticker).
_ISHARES_DOC_API = (
    "https://www.blackrock.com/varnish-api/blk-one01-product-data/product-data"
    "/api/v1/get-fund-document?appType=PRODUCT_PAGE&appSubType=ISHARES"
    "&targetSite=us-ishares&locale=en_US&userType=individual&component=holdings"
    "&portfolioId={portfolio_id}"
)
_ISHARES_URLS = {
    "IWB": _ISHARES_DOC_API.format(portfolio_id="239707"),  # iShares Russell 1000 ETF
    "IWV": _ISHARES_DOC_API.format(portfolio_id="239714"),  # iShares Russell 3000 ETF
}

# iShares uses "Information Technology"; config.SECTOR_ETFS uses "Technology"
_SECTOR_NAME_MAP = {
    "Information Technology": "Technology",
}

# iShares' raw CSV omits the separator for these legacy dual-class tickers
# (e.g. "BRKB" instead of "BRK.B") — yfinance requires the dash form.
_DUAL_CLASS_TICKER_FIX = {
    "BRKB": "BRK-B",
    "BFA": "BF-A",
    "BFB": "BF-B",
    "GEFB": "GEF-B",
    "HEIA": "HEI-A",
    "LENB": "LEN-B",
    "MOGA": "MOG-A",
    "UHALB": "UHAL-B",
}

# Exchange values marking a non-tradable CVR/escrow stub, not a real listed security
_NON_TRADABLE_EXCHANGES = {
    "no market (e.g. unlisted)",
    "non-nms quotation service (nnqs)",
}


# ─────────────────────────────────────────────────────────────────────────────
# Public loaders
# ─────────────────────────────────────────────────────────────────────────────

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


def load_russell1000() -> list[dict]:
    """
    Fetch current Russell 1000 constituents from iShares IWB ETF holdings CSV.
    Returns list of {ticker, name, exchange, sector, industry}.
    """
    return _load_ishares_holdings("IWB")


def load_russell3000() -> list[dict]:
    """
    Fetch current Russell 3000 constituents from iShares IWV ETF holdings CSV.
    Returns list of {ticker, name, exchange, sector, industry}.
    """
    return _load_ishares_holdings("IWV")


# Universe → loader dispatch table
_UNIVERSE_LOADERS = {
    "sp500":       load_sp500,
    "russell1000": load_russell1000,
    "russell3000": load_russell3000,
}


# ─────────────────────────────────────────────────────────────────────────────
# refresh / get_active_tickers
# ─────────────────────────────────────────────────────────────────────────────

def refresh(universe: str = "sp500") -> dict:
    """
    Upsert current constituents into securities + security_universe_tags.
    Marks delistings as active=0 only when the ticker has left all universes.
    Also refreshes sector ETFs, macro instruments, and index benchmarks.
    Returns {added, removed, unchanged}.
    """
    if universe not in _UNIVERSE_LOADERS:
        raise ValueError(
            f"Unknown universe '{universe}'. Valid options: {list(_UNIVERSE_LOADERS)}"
        )

    today = date.today().isoformat()
    constituents = _UNIVERSE_LOADERS[universe]()
    current_tickers = {r["ticker"] for r in constituents}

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
                    (row["name"], row["exchange"], row["sector"],
                     row["industry"], today, ticker),
                )
                if existing["active"] == 0:
                    added += 1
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
                "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) VALUES (?,?,?)",
                (ticker, universe, today),
            )

        # Detect removals: in DB tagged to this universe but gone from current fetch.
        # Only set active=0 if the ticker has no remaining universe memberships.
        db_tickers = {
            r[0] for r in conn.execute(
                "SELECT s.ticker FROM securities s "
                "JOIN security_universe_tags t ON s.ticker = t.ticker "
                "WHERE t.tag = ? AND s.active = 1",
                (universe,),
            ).fetchall()
        }
        for gone in db_tickers - current_tickers:
            # Drop this universe's tag immediately so it can't linger as a stale
            # "other universe" membership the next time a different universe refreshes.
            conn.execute(
                "DELETE FROM security_universe_tags WHERE ticker=? AND tag=?",
                (gone, universe),
            )
            other_universes = conn.execute(
                "SELECT COUNT(*) FROM security_universe_tags WHERE ticker=? AND tag!=?",
                (gone, universe),
            ).fetchone()[0]
            if other_universes == 0:
                conn.execute(
                    "UPDATE securities SET active=0, updated_at=? WHERE ticker=?",
                    (today, gone),
                )
                logger.info("Marked %s inactive (removed from %s, no other universes)", gone, universe)
            else:
                logger.debug("Skipped deactivation of %s — still tagged to another universe", gone)
            removed += 1

        # Refresh ETF/macro/benchmark instruments (same for every universe refresh)
        for sector, etf_ticker in config.SECTOR_ETFS.items():
            _upsert_instrument(conn, etf_ticker, f"{sector} ETF", "etf", today)
            conn.execute(
                "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) VALUES (?,?,?)",
                (etf_ticker, "etf", today),
            )

        for label, macro_ticker in config.MACRO_INSTRUMENTS.items():
            _upsert_instrument(conn, macro_ticker, label.upper(), "etf", today)
            conn.execute(
                "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) VALUES (?,?,?)",
                (macro_ticker, "macro", today),
            )

        for label, index_ticker in config.INDEX_BENCHMARKS.items():
            _upsert_instrument(conn, index_ticker, label.upper(), "etf", today)
            conn.execute(
                "INSERT OR IGNORE INTO security_universe_tags (ticker, tag, added_date) VALUES (?,?,?)",
                (index_ticker, "index", today),
            )

        conn.commit()
    finally:
        conn.close()

    logger.info(
        "security_master.refresh(%s): added=%d removed=%d unchanged=%d",
        universe, added, removed, unchanged,
    )
    return {"added": added, "removed": removed, "unchanged": unchanged}


def get_active_tickers(universe: str = "sp500", security_type: str = None) -> list[str]:
    """
    Return active ticker strings for a given universe tag.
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


# ─────────────────────────────────────────────────────────────────────────────
# iShares CSV loader
# ─────────────────────────────────────────────────────────────────────────────

def _load_ishares_holdings(etf_ticker: str) -> list[dict]:
    """
    Download and parse an iShares ETF holdings CSV.
    Filters to equity rows; normalises ticker and sector names.
    Raises on HTTP error or unrecognised CSV format.
    """
    url = _ISHARES_URLS[etf_ticker]
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; investing-tool/1.0)"},
            timeout=60,
        )
        resp.raise_for_status()
    except Exception as exc:
        logger.error("iShares %s holdings fetch failed: %s", etf_ticker, exc)
        raise

    lines = resp.text.splitlines()

    # Find the header row — the line that contains the column called "Ticker"
    header_idx = None
    for i, line in enumerate(lines):
        # Match quoted or unquoted "Ticker" as a field
        if "Ticker" in line and ("Name" in line or "Asset Class" in line):
            header_idx = i
            break

    if header_idx is None:
        raise ValueError(
            f"Could not find data header in iShares {etf_ticker} CSV. "
            "BlackRock may have changed their format."
        )

    df = pd.read_csv(io.StringIO("\n".join(lines[header_idx:])))

    # Keep only equity rows (filter out cash, futures, etc.)
    if "Asset Class" in df.columns:
        df = df[df["Asset Class"].str.strip().str.lower() == "equity"]

    rows = []
    for _, row in df.iterrows():
        name = str(row.get("Name", "")).strip()
        exchange = str(row.get("Exchange", "")).strip()
        name_tokens = name.upper().replace("-", " ").split()
        is_cvr_or_escrow = name_tokens and name_tokens[-1] in ("CVR", "ESCROW")
        if exchange.lower() in _NON_TRADABLE_EXCHANGES or is_cvr_or_escrow:
            continue

        ticker = _norm_ticker(row.get("Ticker", ""))
        if not ticker:
            continue
        rows.append({
            "ticker":   ticker,
            "name":     name,
            "exchange": exchange,
            "sector":   _norm_sector(row.get("Sector", "")),
            "industry": "",  # iShares doesn't publish sub-industry
        })

    logger.info("iShares %s: parsed %d equity rows", etf_ticker, len(rows))
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# S&P 500 helpers
# ─────────────────────────────────────────────────────────────────────────────

def _load_sp500_wikipedia() -> list[dict]:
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
            "ticker":   ticker,
            "name":     str(row.get("Security", "")),
            "exchange": str(row.get("Headquarters Location", "")),
            "sector":   _norm_sector(row.get("GICS Sector", "")),
            "industry": str(row.get("GICS Sub-Industry", "")),
        })
    return rows


def _normalise_fmp_row(row: dict) -> dict:
    return {
        "ticker":   row.get("symbol", "").replace(".", "-").strip(),
        "name":     row.get("name", ""),
        "exchange": row.get("exchangeShortName", ""),
        "sector":   _norm_sector(row.get("sector", "")),
        "industry": row.get("subSector", ""),
    }


def _upsert_instrument(conn, ticker: str, name: str, security_type: str, today: str) -> None:
    existing = conn.execute(
        "SELECT ticker FROM securities WHERE ticker=?", (ticker,)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE securities SET name=?, security_type=?, active=1, updated_at=? WHERE ticker=?",
            (name, security_type, today, ticker),
        )
    else:
        conn.execute(
            "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
            "VALUES (?,?,?,1,?,?)",
            (ticker, name, security_type, today, today),
        )


# ─────────────────────────────────────────────────────────────────────────────
# Shared normalization helpers
# ─────────────────────────────────────────────────────────────────────────────

def _norm_ticker(val) -> str:
    """Strip, replace dots with dashes, discard placeholder values, fix known dual-class tickers."""
    t = str(val).strip().replace(".", "-")
    if t in ("-", "nan", ""):
        return ""
    return _DUAL_CLASS_TICKER_FIX.get(t, t)


def _norm_sector(val) -> str:
    """Normalise sector names to match config.SECTOR_ETFS keys."""
    s = str(val).strip()
    return _SECTOR_NAME_MAP.get(s, s)
