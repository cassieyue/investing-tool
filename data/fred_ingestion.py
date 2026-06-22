"""
FRED data ingestion — 10-year (DGS10) and 2-year (DGS2) Treasury yields.
Used by macro_regime to compute the yield curve spread.
"""
import logging
from datetime import date, timedelta

import requests

import config
from db import connection

logger = logging.getLogger(__name__)

_FRED_BASE = "https://api.stlouisfed.org/fred"
_SERIES = ["DGS10", "DGS2"]


def bulk_load(years: int = 5) -> dict:
    """
    Load 'years' of historical data for DGS10 and DGS2.
    Returns {DGS10: rows_loaded, DGS2: rows_loaded}.
    """
    start = (date.today() - timedelta(days=years * 366)).isoformat()
    end = date.today().isoformat()
    counts = {}
    for series_id in _SERIES:
        rows = _fetch_observations(series_id, start, end)
        if rows:
            connection.executemany(
                "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
                rows,
            )
        counts[series_id] = len(rows)
        logger.info("FRED bulk_load %s: %d rows", series_id, len(rows))
    return counts


def fetch_latest() -> dict:
    """
    Fetch observations since the last stored date for each series.
    Returns {DGS10: new_rows, DGS2: new_rows}.
    """
    today = date.today().isoformat()
    counts = {}
    for series_id in _SERIES:
        row = connection.fetchone(
            "SELECT MAX(date) AS last_date FROM fred_data WHERE series_id=?",
            (series_id,),
        )
        last_date = row["last_date"] if row and row["last_date"] else None
        start = _next_day(last_date) if last_date else (
            date.today() - timedelta(days=30)
        ).isoformat()

        rows = _fetch_observations(series_id, start, today)
        if rows:
            connection.executemany(
                "INSERT OR REPLACE INTO fred_data (date, series_id, value) VALUES (?,?,?)",
                rows,
            )
        counts[series_id] = len(rows)
        logger.info("FRED fetch_latest %s: %d new rows", series_id, len(rows))
    return counts


def get_yield_curve(as_of_date: str) -> float | None:
    """
    Return DGS10 - DGS2 spread on or before as_of_date.
    Returns None if either series is unavailable (caller falls back to 4-factor regime).
    """
    dgs10 = _latest_value("DGS10", as_of_date)
    dgs2 = _latest_value("DGS2", as_of_date)
    if dgs10 is None or dgs2 is None:
        return None
    return round(dgs10 - dgs2, 4)


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _fetch_observations(series_id: str, start: str, end: str) -> list[tuple]:
    """
    Fetch FRED observations. "." values (weekend/holiday) stored as NULL.
    Returns list of (date, series_id, value) tuples ready for executemany.
    """
    params = {
        "series_id": series_id,
        "observation_start": start,
        "observation_end": end,
        "file_type": "json",
    }
    if config.FRED_API_KEY:
        params["api_key"] = config.FRED_API_KEY

    try:
        resp = requests.get(f"{_FRED_BASE}/series/observations", params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("FRED fetch failed for %s: %s", series_id, exc)
        return []

    rows = []
    for obs in data.get("observations", []):
        val_str = obs.get("value", ".")
        value = None if val_str == "." else _safe_float(val_str)
        rows.append((obs["date"], series_id, value))
    return rows


def _latest_value(series_id: str, as_of_date: str) -> float | None:
    row = connection.fetchone(
        """SELECT value FROM fred_data
           WHERE series_id=? AND date<=? AND value IS NOT NULL
           ORDER BY date DESC LIMIT 1""",
        (series_id, as_of_date),
    )
    return row["value"] if row else None


def _next_day(date_str: str) -> str:
    from datetime import datetime
    return (datetime.fromisoformat(date_str) + timedelta(days=1)).strftime("%Y-%m-%d")


def _safe_float(val) -> float | None:
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
