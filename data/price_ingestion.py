"""
Price data ingestion — daily OHLCV + adjusted close.
Primary source: yfinance (free, no key).
Fallback per ticker: FMP /v3/historical-price-full.
"""
import logging
import time
from datetime import date, timedelta

import pandas as pd
import requests
import yfinance as yf

import config
from db import connection

logger = logging.getLogger(__name__)

_FMP_BASE = "https://financialmodelingprep.com/api"
_BATCH_SIZE = 100  # yfinance multi-ticker download limit per call
_BATCH_SLEEP_SECS = 1.0        # pause between successful batches
_BATCH_RETRY_SLEEP_SECS = 5.0  # backoff before retrying a failed batch once

# gap_detection() only alerts on these universes — see gap_detection() docstring
_GAP_DETECTION_PRIORITY_UNIVERSES = ("sp500", "russell1000", "russell3000", "etf", "macro", "index")


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

def bulk_load(tickers: list[str], years: int = 5) -> dict:
    """
    Download and store 'years' of daily history for all tickers.
    yfinance in batches of 100 (retried once on failure); FMP fallback for
    any ticker with zero rows. Returns {loaded: int, failed: list[str]}.
    """
    loaded = 0
    failed = []

    batches = [tickers[i:i + _BATCH_SIZE] for i in range(0, len(tickers), _BATCH_SIZE)]
    logger.info("bulk_load: %d tickers, %d batches", len(tickers), len(batches))

    end = date.today().isoformat()
    start = (date.today() - timedelta(days=years * 366)).isoformat()

    for batch_idx, batch in enumerate(batches):
        logger.debug("batch %d/%d (%d tickers)", batch_idx + 1, len(batches), len(batch))

        df = _download_batch_with_retry(
            tickers=" ".join(batch),
            period=f"{years}y",
            auto_adjust=False,
            progress=False,
            threads=False,
        )

        zero_tickers = batch
        try:
            if df is not None and not df.empty:
                rows, zero_tickers = _reshape_yfinance(df, batch)
                if rows:
                    connection.executemany(_UPSERT_PRICES, rows)
                    loaded += len(rows)
        except Exception as exc:
            # Reshape/write failure must not abort the remaining batches — treat
            # every ticker in this batch as needing the FMP per-ticker fallback.
            logger.warning(
                "yfinance batch reshape/write failed: %s — falling back to FMP per-ticker", exc
            )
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

        if batch_idx < len(batches) - 1:
            time.sleep(_BATCH_SLEEP_SECS)

    logger.info("bulk_load done: loaded=%d failed=%d", loaded, len(failed))
    return {"loaded": loaded, "failed": failed}


def incremental_update(tickers: list[str], as_of_date: str) -> dict:
    """
    Update tickers from the day after their last stored date up to
    as_of_date, batched at _BATCH_SIZE per yfinance call (like bulk_load) —
    critical once this covers the full active-security universe rather than
    a small curated set: one call per ticker does not scale to ~11,000+
    tickers/night without a serious yfinance rate-limit risk.
    Runs gap_detection after all updates complete.
    Returns {updated: int, skipped: int, failed: list[str]}.
    """
    updated = skipped = 0
    failed = []

    to_fetch = []  # list of (ticker, start_date)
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
        to_fetch.append((ticker, start))

    end = _next_calendar_day(as_of_date)
    batches = [to_fetch[i:i + _BATCH_SIZE] for i in range(0, len(to_fetch), _BATCH_SIZE)]

    for batch_idx, batch in enumerate(batches):
        batch_tickers = [t for t, _ in batch]
        batch_start = min(s for _, s in batch)  # widest lookback needed by any ticker in this batch
        per_ticker_start = dict(batch)  # each ticker's own (narrower) start, for the FMP fallback

        df = _download_batch_with_retry(
            tickers=" ".join(batch_tickers),
            start=batch_start,
            end=end,
            auto_adjust=False,
            progress=False,
            threads=False,
        )

        zero_tickers = batch_tickers
        try:
            if df is not None and not df.empty:
                rows, zero_tickers = _reshape_yfinance(df, batch_tickers)
                if rows:
                    connection.executemany(_UPSERT_PRICES, rows)
                    updated += len(rows)
        except Exception as exc:
            # Reshape/write failure must not abort the nightly job — treat every
            # ticker in this batch as needing the FMP per-ticker fallback.
            logger.warning(
                "yfinance batch reshape/write failed: %s — falling back to FMP per-ticker", exc
            )
            zero_tickers = batch_tickers

        for ticker in zero_tickers:
            fmp_rows = _load_fmp_fallback(ticker, per_ticker_start[ticker], as_of_date)
            if fmp_rows:
                connection.executemany(_UPSERT_PRICES, fmp_rows)
                updated += len(fmp_rows)
            else:
                failed.append(ticker)

        if batch_idx < len(batches) - 1:
            time.sleep(_BATCH_SLEEP_SECS)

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
    Flag tickers whose last stored price is more than 2 trading days before
    as_of_date. Scoped to the priority universes (sp500/russell1000/
    russell3000/curated etf/macro/index) — the broad all_us_equity/
    all_us_etf/mutual_fund long tail includes many genuinely stale/
    delisted/thinly-traded names that would otherwise flood the alerts
    table every night once the Phase 0.5 full-universe price backfill lands.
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

    placeholders = ",".join("?" * len(_GAP_DETECTION_PRIORITY_UNIVERSES))
    rows = connection.fetchall(
        f"""SELECT p.ticker, MAX(p.date) AS last_date
            FROM prices p
            JOIN security_universe_tags t ON t.ticker = p.ticker
            WHERE t.tag IN ({placeholders})
            GROUP BY p.ticker""",
        _GAP_DETECTION_PRIORITY_UNIVERSES,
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


def _download_batch_with_retry(tickers: str, **yf_kwargs) -> pd.DataFrame | None:
    """
    Call yf.download once, retrying after a short backoff if it raises.
    Returns the DataFrame on success (which may itself be empty), or None
    if both attempts raised — callers treat None the same as "nothing came
    back" and fall back to the per-ticker FMP path.
    """
    for attempt in (1, 2):
        try:
            return yf.download(tickers=tickers, **yf_kwargs)
        except Exception as exc:
            if attempt == 1:
                logger.warning("yfinance batch failed (attempt 1/2): %s — retrying after backoff", exc)
                time.sleep(_BATCH_RETRY_SLEEP_SECS)
            else:
                logger.warning("yfinance batch failed (attempt 2/2): %s — falling back to FMP per-ticker", exc)
    return None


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
                tup = _to_price_tuple(ticker, idx, r)
                if tup is not None:
                    rows.append(tup)
    else:
        # Single ticker: flat columns
        ticker = requested_tickers[0]
        df = df.dropna(subset=["Adj Close"])
        if df.empty:
            zero_tickers.append(ticker)
        else:
            for idx, r in df.iterrows():
                tup = _to_price_tuple(ticker, idx, r)
                if tup is not None:
                    rows.append(tup)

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
