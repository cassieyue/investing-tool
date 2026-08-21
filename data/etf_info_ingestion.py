"""
ETF / mutual fund metadata enrichment.
Source: yfinance .info (free, no API key — ADR-12: no FMP dependency in this pipeline).
Mutual funds are additionally enriched from config/mutual_fund_data.csv (a static
reference download) for fund_category/fund_family/expense_ratio/ms_rating — yfinance's
.info reliably returns aum/expense_ratio for mutual funds but not category/family, so
the CSV takes priority for those fields when a ticker is present in it.
Staleness gate: skips tickers enriched within _STALE_DAYS.
"""
import csv
import logging
import time
from datetime import date, timedelta

import yfinance as yf

import config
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
    Enrich active ETF/mutual_fund securities with fund metadata from yfinance,
    overlaid with config/mutual_fund_data.csv for mutual_fund tickers present
    in that file (category/fund_family/expense_ratio/ms_rating).
    Skips tickers whose fund_category_date is within stale_days.
    Marks a ticker "visited" (updates fund_category_date only) on a soft
    failure — no meaningful data returned from either source — so it isn't
    retried every run.
    Returns {enriched, skipped, failed}.
    """
    stale_cutoff = (date.today() - timedelta(days=stale_days)).isoformat()
    today = date.today().isoformat()
    csv_lookup = _load_mutual_fund_csv()

    rows = connection.fetchall(
        """SELECT ticker, security_type FROM securities
           WHERE active=1 AND security_type IN ('etf', 'mutual_fund')
             AND (fund_category_date IS NULL OR fund_category_date < ?)
           ORDER BY ticker""",
        (stale_cutoff,),
    )
    tickers = [(r["ticker"], r["security_type"]) for r in rows]

    enriched = skipped = 0
    failed = []

    for ticker, security_type in tickers:
        try:
            data = _fetch_fund_info(ticker)
        except Exception as exc:
            logger.warning("etf_info_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
            time.sleep(throttle_secs)
            continue

        if security_type == "mutual_fund" and ticker in csv_lookup:
            csv_data = _parse_csv_fund_row(csv_lookup[ticker])
            data = data or dict.fromkeys(
                ("category", "fund_family", "aum", "ms_rating",
                 "expense_ratio", "dividend_rate", "inception_date", "description")
            )
            for key in ("category", "fund_family", "expense_ratio", "ms_rating"):
                if csv_data[key] is not None:
                    data[key] = csv_data[key]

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


def _load_mutual_fund_csv() -> dict[str, dict]:
    """
    Load config/mutual_fund_data.csv once per refresh run, keyed by ticker.
    Static reference data (category/expense-ratio/Morningstar rating) for the
    user-maintained mutual fund list — richer and more reliable for these
    fields than yfinance's .info, which returns nothing useful for them on
    mutual fund tickers. Returns {} if the file doesn't exist.
    """
    path = config.BASE_DIR / "config" / "mutual_fund_data.csv"
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {
            row["Ticker"].strip(): row
            for row in csv.DictReader(f)
            if row.get("Ticker", "").strip()
        }


def _parse_csv_fund_row(row: dict) -> dict:
    """Convert a mutual_fund_data.csv row into the same field shape _fetch_fund_info() returns."""
    expense_str = (row.get("Gross Expense Ratio") or "").strip().rstrip("%")
    expense_ratio = float(expense_str) / 100 if expense_str else None

    rating_str = (row.get("Morningstar Overall Rating") or "").strip()
    digits = "".join(c for c in rating_str if c.isdigit())
    ms_rating = int(digits) if digits else None

    return {
        "category":       row.get("Fund Category") or None,
        "fund_family":    row.get("Entity Name") or None,
        "expense_ratio":  expense_ratio,
        "ms_rating":      ms_rating,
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
