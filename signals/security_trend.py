"""
Daily per-security trend signals: MA structure, RSI, MACD, and relative
strength vs. sector ETF. Populates security_trend, which feeds
signals/macro_regime.py's breadth factor (F2) and any future screener rules.

Indicators are computed directly via pandas rolling()/ewm() — Wilder's
smoothing for RSI, dual-EMA (adjust=False) for MACD — rather than
pandas-ta, which cannot be installed on this project's Python 3.14 (a
transitive numba constraint). See dev/arch-design.md §16 (ADR-32).

Read-only over prices/securities; only writes to security_trend and, for
tickers with insufficient history, alerts.
"""
import logging

import pandas as pd

import config
from db import connection

logger = logging.getLogger(__name__)

_LOOKBACK_DAYS = 210      # 200MA window + ~35-day MACD/RSI warmup
_MIN_TRADING_DAYS = 60    # below this, skip the ticker entirely
_RS_LOOKBACK_DAYS = 65    # ~13 weeks, for relative strength vs sector
_RSI_PERIOD = 14
_MACD_FAST, _MACD_SLOW, _MACD_SIGNAL = 12, 26, 9


def compute_batch(tickers: list[str], as_of_date: str) -> dict:
    """
    For each ticker, upsert a security_trend row for as_of_date.
    Returns {"computed": int, "skipped": int, "failed": list[str]}.
    "skipped" = fewer than _MIN_TRADING_DAYS trading days of price history
    (a data_gap alert is logged for each). "failed" = an unexpected
    exception while processing that ticker.
    """
    computed = 0
    skipped = 0
    failed = []

    for ticker in tickers:
        try:
            prices = _price_series(ticker, as_of_date, _LOOKBACK_DAYS)
            if len(prices) < _MIN_TRADING_DAYS:
                skipped += 1
                connection.execute(
                    """INSERT INTO alerts (date, ticker, alert_type, message)
                       VALUES (?,?,?,?)""",
                    (
                        as_of_date, ticker, "data_gap",
                        f"security_trend: only {len(prices)} trading days available "
                        f"(need {_MIN_TRADING_DAYS})",
                    ),
                )
                continue

            is_etf = _is_etf(ticker)

            ma50 = prices.rolling(window=50).mean()
            ma200 = prices.rolling(window=200).mean()
            latest = prices.iloc[-1]

            above_50ma = None if pd.isna(ma50.iloc[-1]) else bool(latest > ma50.iloc[-1])
            above_200ma = None if pd.isna(ma200.iloc[-1]) else bool(latest > ma200.iloc[-1])
            ma_alignment = (
                None
                if pd.isna(ma50.iloc[-1]) or pd.isna(ma200.iloc[-1])
                else bool(ma50.iloc[-1] > ma200.iloc[-1])
            )

            rsi = _rsi(prices)

            if is_etf:
                macd_signal = None
                rs_vs_sector = None
            else:
                macd_signal = _macd_signal(prices)
                rs_vs_sector = _rs_vs_sector(ticker, as_of_date)

            connection.execute(
                """INSERT OR REPLACE INTO security_trend
                   (date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (as_of_date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector),
            )
            computed += 1
        except Exception as exc:
            failed.append(ticker)
            logger.exception("security_trend.compute_batch failed for %s: %s", ticker, exc)

    return {"computed": computed, "skipped": skipped, "failed": failed}


def _price_series(ticker: str, as_of_date: str, lookback_days: int) -> pd.Series:
    """adj_close, oldest-first, up to lookback_days rows on/before as_of_date."""
    rows = connection.fetchall(
        """SELECT date, adj_close FROM prices
           WHERE ticker=? AND date<=?
           ORDER BY date DESC LIMIT ?""",
        (ticker, as_of_date, lookback_days),
    )
    if not rows:
        return pd.Series(dtype=float)
    rows = list(reversed(rows))
    return pd.Series([r["adj_close"] for r in rows], index=[r["date"] for r in rows])


def _is_etf(ticker: str) -> bool:
    row = connection.fetchone("SELECT security_type FROM securities WHERE ticker=?", (ticker,))
    return bool(row and row["security_type"] == "etf")


def _rsi(prices: pd.Series) -> float | None:
    """Wilder's smoothing RSI — ewm(alpha=1/period, adjust=False), not a
    simple rolling mean of gains/losses."""
    delta = prices.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.ewm(alpha=1 / _RSI_PERIOD, min_periods=_RSI_PERIOD, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / _RSI_PERIOD, min_periods=_RSI_PERIOD, adjust=False).mean()
    last_gain, last_loss = avg_gain.iloc[-1], avg_loss.iloc[-1]
    if pd.isna(last_gain) or pd.isna(last_loss):
        return None
    if last_loss == 0:
        return 100.0
    rs = last_gain / last_loss
    return round(100 - (100 / (1 + rs)), 2)


def _macd_signal(prices: pd.Series) -> str | None:
    """Dual EMA, adjust=False (matches Wilder-style recursive EMA — pandas'
    default adjust=True would silently produce different values)."""
    ema_fast = prices.ewm(span=_MACD_FAST, adjust=False).mean()
    ema_slow = prices.ewm(span=_MACD_SLOW, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=_MACD_SIGNAL, adjust=False).mean()
    if pd.isna(macd_line.iloc[-1]) or pd.isna(signal_line.iloc[-1]):
        return None
    return "bullish" if macd_line.iloc[-1] > signal_line.iloc[-1] else "bearish"


def _rs_vs_sector(ticker: str, as_of_date: str) -> float | None:
    """(ticker_today/ticker_65d_ago) / (etf_today/etf_65d_ago), >1.0 means
    the ticker outperformed its sector ETF over the trailing 13 weeks."""
    row = connection.fetchone("SELECT sector FROM securities WHERE ticker=?", (ticker,))
    sector = row["sector"] if row else None
    sector_etf = config.SECTOR_ETFS.get(sector)
    if not sector_etf:
        return None

    ticker_prices = _price_series(ticker, as_of_date, _RS_LOOKBACK_DAYS)
    etf_prices = _price_series(sector_etf, as_of_date, _RS_LOOKBACK_DAYS)
    if len(ticker_prices) < _RS_LOOKBACK_DAYS or len(etf_prices) < _RS_LOOKBACK_DAYS:
        return None

    ticker_return = ticker_prices.iloc[-1] / ticker_prices.iloc[0]
    etf_return = etf_prices.iloc[-1] / etf_prices.iloc[0]
    return round(ticker_return / etf_return, 4)
