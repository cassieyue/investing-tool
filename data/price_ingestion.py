"""
Price data ingestion — daily OHLCV + adjusted close.
Primary source: yfinance (free, no key).
Fallback per ticker: FMP /v3/historical-price-full.
"""
import logging
from datetime import date, timedelta

import pandas as pd
import requests
import yfinance as yf

import config
from db import connection

logger = logging.getLogger(__name__)

_FMP_BASE = "https://financialmodelingprep.com/api"
_BATCH_SIZE = 100  # yfinance multi-ticker download limit per call


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

def bulk_load(tickers: list[str], years: int = 5) -> dict:
    """
    Download and store 'years' of daily history for all tickers.
    yfinance in batches of 100; FMP fallback for any ticker with zero rows.
    Returns {loaded: int, failed: list[str]}.
    """
    loaded = 0
    failed = []

    batches = [tickers[i:i + _BATCH_SIZE] for i in range(0, len(tickers), _BATCH_SIZE)]
    logger.info("bulk_load: %d tickers, %d batches", len(tickers), len(batches))

    end = date.today().isoformat()
    start = (date.today() - timedelta(days=years * 366)).isoformat()

    for batch_idx, batch in enumerate(batches):
        logger.debug("batch %d/%d (%d tickers)", batch_idx + 1, len(batches), len(batch))
        zero_tickers = batch
        try:
            df = yf.download(
                tickers=" ".join(batch),
                period=f"{years}y",
                auto_adjust=False,
                progress=False,
                threads=False,
            )
            if not df.empty:
                rows, zero_tickers = _reshape_yfinance(df, batch)
                if rows:
                    connection.executemany(_UPSERT_PRICES, rows)
                    loaded += len(rows)

        except Exception as exc:
            logger.warning("yfinance batch failed: %s — falling back to FMP per-ticker", exc)
            zero_tickers = batch

        # FMP fallback for any ticker yfinance returned nothing for — whether the
        # whole batch call failed/came back empty, or just individual tickers within it
        for ticker in zero_tickers:
            fmp_rows = _load_fmp_fallback(ticker, start, end)
            if fmp_rows:
                connection.executemany(_UPSERT_PRICES, fmp_rows)
                loaded += len(fmp_rows)
            else:
                failed.append(ticker)

    logger.info("bulk_load done: loaded=%d failed=%d", loaded, len(failed))
    return {"loaded": loaded, "failed": failed}


def incremental_update(tickers: list[str], as_of_date: str) -> dict:
    """
    Update each ticker from the day after its last stored date up to as_of_date.
    Runs gap_detection after all updates complete.
    Returns {updated: int, skipped: int, failed: list[str]}.
    """
    updated = skipped = 0
    failed = []

    for ticker in tickers:
        row = connection.fetchone(
            "SELECT MAX(date) AS last_date FROM prices WHERE ticker=?", (ticker,)
        )
        last_date = row["last_date"] if row else None

        if last_date == as_of_date:
            skipped += 1
            continue

        start = _next_calendar_day(last_date) if last_date else (
            date.today() - timedelta(days=365)
        ).isoformat()

        try:
            df = yf.download(
                tickers=ticker,
                start=start,
                end=_next_calendar_day(as_of_date),
                auto_adjust=False,
                progress=False,
            )
            if not df.empty:
                rows, _ = _reshape_yfinance(df, [ticker])
                if rows:
                    connection.executemany(_UPSERT_PRICES, rows)
                    updated += len(rows)
                    continue
        except Exception as exc:
            logger.debug("yfinance incremental failed for %s: %s", ticker, exc)

        # FMP fallback
        fmp_rows = _load_fmp_fallback(ticker, start, as_of_date)
        if fmp_rows:
            connection.executemany(_UPSERT_PRICES, fmp_rows)
            updated += len(fmp_rows)
        else:
            failed.append(ticker)

    gap_detection(as_of_date)
    return {"updated": updated, "skipped": skipped, "failed": failed}


def fetch_fmp_prices(ticker: str, start: str, end: str) -> pd.DataFrame | None:
    """
    Fetch historical prices from FMP for a single ticker.
    Returns DataFrame with columns matching the prices table, or None on failure.
    """
    if not config.FMP_API_KEY:
        return None
    try:
        resp = requests.get(
            f"{_FMP_BASE}/v3/historical-price-full/{ticker}",
            params={"from": start, "to": end, "apikey": config.FMP_API_KEY},
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        historical = data.get("historical", [])
        if not historical:
            return None
        df = pd.DataFrame(historical)
        df = df.rename(columns={"adjClose": "adj_close"})
        df["ticker"] = ticker
        cols = ["ticker", "date", "open", "high", "low", "close", "adj_close", "volume"]
        df = df[[c for c in cols if c in df.columns]]
        return df
    except Exception as exc:
        logger.warning("FMP price fetch failed for %s: %s", ticker, exc)
        _log_alert("api_error", ticker, f"FMP price fetch failed: {exc}")
        return None


def gap_detection(as_of_date: str) -> list[str]:
    """
    Flag tickers whose last stored price is more than 2 trading days before as_of_date.
    Writes data_gap alerts and returns list of flagged tickers.
    """
    start_window = (
        pd.Timestamp(as_of_date) - pd.Timedelta(days=14)
    ).strftime("%Y-%m-%d")
    trading_days = get_trading_days(start_window, as_of_date)
    if len(trading_days) < 3:
        return []

    # The most recent 3 trading days we expect data for
    threshold = trading_days[-3]

    rows = connection.fetchall(
        "SELECT ticker, MAX(date) AS last_date FROM prices GROUP BY ticker"
    )
    flagged = []
    for row in rows:
        if row["last_date"] is None or row["last_date"] < threshold:
            ticker = row["ticker"]
            flagged.append(ticker)
            _log_alert(
                "data_gap", ticker,
                f"Missing price data since {row['last_date']} (threshold {threshold})",
            )
            logger.warning("Data gap: %s last_date=%s", ticker, row["last_date"])

    return flagged


def get_trading_days(start: str, end: str) -> list[str]:
    """
    Return sorted list of US trading days (NYSE business days) between start and end inclusive.
    Uses pd.bdate_range filtered to US market calendar.
    """
    try:
        import pandas_market_calendars as mcal
        nyse = mcal.get_calendar("NYSE")
        schedule = nyse.schedule(start_date=start, end_date=end)
        return [d.strftime("%Y-%m-%d") for d in schedule.index]
    except ImportError:
        # Fallback: standard business days (Mon–Fri, no holiday adjustment)
        days = pd.bdate_range(start=start, end=end)
        return [d.strftime("%Y-%m-%d") for d in days]


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

_UPSERT_PRICES = """
INSERT OR REPLACE INTO prices (ticker, date, open, high, low, close, adj_close, volume)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def _reshape_yfinance(df: pd.DataFrame, requested_tickers: list[str]) -> tuple[list[tuple], list[str]]:
    """
    Convert yfinance download output to a flat list of DB row tuples.
    Returns (rows, zero_tickers) where zero_tickers had no data in this download.
    Handles both single-ticker (flat columns) and multi-ticker (MultiIndex) output.
    """
    rows = []
    zero_tickers = []

    # Strip timezone from DatetimeIndex
    if hasattr(df.index, "tz") and df.index.tz is not None:
        df.index = df.index.tz_localize(None)

    if isinstance(df.columns, pd.MultiIndex):
        # Multi-ticker: columns are (Price, Ticker)
        for ticker in requested_tickers:
            try:
                t_df = df.xs(ticker, level=1, axis=1).dropna(subset=["Adj Close"])
            except KeyError:
                zero_tickers.append(ticker)
                continue
            if t_df.empty:
                zero_tickers.append(ticker)
                continue
            for idx, r in t_df.iterrows():
                rows.append(_to_price_tuple(ticker, idx, r))
    else:
        # Single ticker: flat columns
        ticker = requested_tickers[0]
        df = df.dropna(subset=["Adj Close"])
        if df.empty:
            zero_tickers.append(ticker)
        else:
            for idx, r in df.iterrows():
                rows.append(_to_price_tuple(ticker, idx, r))

    return rows, zero_tickers


def _to_price_tuple(ticker: str, idx, row) -> tuple:
    date_str = pd.Timestamp(idx).strftime("%Y-%m-%d")
    adj_close = float(row.get("Adj Close", 0))
    # Skip clearly bad rows
    if adj_close <= 0:
        return None
    return (
        ticker,
        date_str,
        _safe_float(row.get("Open")),
        _safe_float(row.get("High")),
        _safe_float(row.get("Low")),
        _safe_float(row.get("Close")),
        adj_close,
        _safe_int(row.get("Volume")),
    )


def _load_fmp_fallback(ticker: str, start: str, end: str) -> list[tuple]:
    df = fetch_fmp_prices(ticker, start, end)
    if df is None or df.empty:
        return []
    rows = []
    for _, r in df.iterrows():
        adj = _safe_float(r.get("adj_close"))
        if not adj or adj <= 0:
            continue
        rows.append((
            ticker,
            str(r.get("date", "")),
            _safe_float(r.get("open")),
            _safe_float(r.get("high")),
            _safe_float(r.get("low")),
            _safe_float(r.get("close")),
            adj,
            _safe_int(r.get("volume")),
        ))
    return rows


def _next_calendar_day(date_str: str) -> str:
    return (pd.Timestamp(date_str) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")


def _safe_float(val) -> float | None:
    try:
        f = float(val)
        return f if not pd.isna(f) else None
    except (TypeError, ValueError):
        return None


def _safe_int(val) -> int | None:
    try:
        f = float(val)
        return int(f) if not pd.isna(f) else None
    except (TypeError, ValueError):
        return None


def _log_alert(alert_type: str, ticker: str | None, message: str) -> None:
    try:
        connection.execute(
            "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,?,?,?,0)",
            (date.today().isoformat(), ticker, alert_type, message),
        )
    except Exception:
        pass
