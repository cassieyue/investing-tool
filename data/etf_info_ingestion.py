"""
ETF / mutual fund metadata enrichment.
Source: yfinance .info (free, no API key — ADR-12: no FMP dependency in this pipeline).
Staleness gate: skips tickers enriched within _STALE_DAYS.
"""
import logging
import time
from datetime import date, timedelta

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_STALE_DAYS = 30
_THROTTLE_SECS = 0.5

_ENRICH_SQL = """
UPDATE securities SET
    fund_category      = ?,
    fund_family         = ?,
    aum                 = ?,
    ms_rating           = ?,
    expense_ratio       = ?,
    dividend_rate       = ?,
    inception_date      = ?,
    description         = ?,
    fund_category_date  = ?
WHERE ticker = ?
"""


def refresh_etf_info(stale_days: int = _STALE_DAYS, throttle_secs: float = _THROTTLE_SECS) -> dict:
    """
    Enrich active ETF/mutual_fund securities with fund metadata from yfinance.
    Skips tickers whose fund_category_date is within stale_days.
    Marks a ticker "visited" (updates fund_category_date only) on a soft
    failure — no meaningful data returned — so it isn't retried every run.
    Returns {enriched, skipped, failed}.
    """
    stale_cutoff = (date.today() - timedelta(days=stale_days)).isoformat()
    today = date.today().isoformat()

    rows = connection.fetchall(
        """SELECT ticker FROM securities
           WHERE active=1 AND security_type IN ('etf', 'mutual_fund')
             AND (fund_category_date IS NULL OR fund_category_date < ?)
           ORDER BY ticker""",
        (stale_cutoff,),
    )
    tickers = [r["ticker"] for r in rows]

    enriched = skipped = 0
    failed = []

    for ticker in tickers:
        try:
            data = _fetch_fund_info(ticker)
        except Exception as exc:
            logger.warning("etf_info_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
            time.sleep(throttle_secs)
            continue

        if data is None:
            # Soft failure — nothing meaningful returned. Mark visited so we
            # don't retry every run, but don't count it as a hard failure.
            connection.execute(
                "UPDATE securities SET fund_category_date=? WHERE ticker=?",
                (today, ticker),
            )
            skipped += 1
        else:
            connection.execute(_ENRICH_SQL, (
                data["category"], data["fund_family"], data["aum"],
                data["ms_rating"], data["expense_ratio"], data["dividend_rate"],
                data["inception_date"], data["description"], today, ticker,
            ))
            enriched += 1

        time.sleep(throttle_secs)

    logger.info(
        "etf_info_ingestion.refresh_etf_info: enriched=%d skipped=%d failed=%d (of %d stale)",
        enriched, skipped, len(failed), len(tickers),
    )
    return {"enriched": enriched, "skipped": skipped, "failed": failed}


def _fetch_fund_info(ticker: str) -> dict | None:
    """Fetch metadata for one ETF/mutual fund. Returns None if nothing useful came back."""
    info = yf.Ticker(ticker).info or {}

    aum = info.get("totalAssets") or info.get("netAssets")
    ms_rating = info.get("morningStarOverallRating")

    # Require at least one meaningful field, otherwise this fetch is a soft failure.
    if aum is None and ms_rating is None:
        return None

    desc = info.get("longBusinessSummary") or ""
    return {
        "category":       info.get("category"),
        "fund_family":    info.get("fundFamily"),
        "aum":            float(aum) if aum is not None else None,
        "ms_rating":      ms_rating,
        "expense_ratio":  info.get("netExpenseRatio"),
        "dividend_rate":  info.get("dividendRate"),
        "inception_date": _parse_inception(info.get("fundInceptionDate")),
        "description":    desc[:500] if desc else None,
    }


def _parse_inception(ts) -> str | None:
    """Convert a Unix timestamp (as returned by yfinance) to YYYY-MM-DD."""
    if ts is None:
        return None
    try:
        from datetime import datetime, timezone
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return None
