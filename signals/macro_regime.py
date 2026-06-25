"""
Macro regime scoring.
Computes a 5-factor score (0–5) and classifies the market as Risk-On / Neutral / Risk-Off.

Factors:
  F1: SPY vs 200-day MA         — trend confirmation
  F2: Market breadth (% S&P 500 above 50MA) — participation (requires Week 4 security_trend)
  F3: VIX < 20                  — volatility regime
  F4: Yield curve (10Y - short) — recession signal; None if FRED data unavailable
  F5: HYG vs 50MA               — credit conditions proxy

Degradation:
  F4 can be None (FRED unavailable) → factors_used = 4, thresholds adjust to 3/2/1.
  F2 returns 0 (not None) if security_trend is empty — conservative default until Week 4.
"""
import logging

import pandas as pd

from data import fred_ingestion
from db import connection
import config

logger = logging.getLogger(__name__)


def compute(as_of_date: str) -> dict:
    """
    Compute macro regime for as_of_date. Upserts result into macro_signals.
    Returns dict with all factor values, regime_score, regime, and factors_used.
    """
    spy_price = _latest_price("SPY", as_of_date)
    spy_ma200 = _rolling_mean("SPY", as_of_date, 200)
    f1 = _score(spy_price is not None and spy_ma200 is not None and spy_price > spy_ma200)

    breadth_pct = _breadth_pct(as_of_date)
    f2 = _score(breadth_pct is not None and breadth_pct >= 60)

    vix = _latest_price("^VIX", as_of_date)
    f3 = _score(vix is not None and vix < 20)

    yield_curve = fred_ingestion.get_yield_curve(as_of_date)
    f4 = _score(yield_curve > 0) if yield_curve is not None else None

    hyg_price = _latest_price("HYG", as_of_date)
    hyg_ma50 = _rolling_mean("HYG", as_of_date, 50)
    f5 = _score(hyg_price is not None and hyg_ma50 is not None and hyg_price > hyg_ma50)

    active = [f for f in [f1, f2, f3, f4, f5] if f is not None]
    score = sum(active)
    factors_used = len(active)

    if factors_used >= 5:
        regime = "Risk-On" if score >= 4 else ("Neutral" if score == 3 else "Risk-Off")
    else:
        regime = "Risk-On" if score >= 3 else ("Neutral" if score == 2 else "Risk-Off")

    hy_spread = (
        round(hyg_price - hyg_ma50, 4)
        if hyg_price is not None and hyg_ma50 is not None
        else None
    )

    result = {
        "date": as_of_date,
        "spx_vs_200ma": f1,
        "breadth_pct": breadth_pct,
        "vix": vix,
        "yield_curve": yield_curve,
        "hy_spread": hy_spread,
        "regime_score": score,
        "regime": regime,
        "factors_used": factors_used,
    }

    connection.execute(
        """INSERT OR REPLACE INTO macro_signals
           (date, spx_vs_200ma, breadth_pct, vix, yield_curve, hy_spread,
            regime_score, regime, factors_used)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (as_of_date, f1, breadth_pct, vix, yield_curve, hy_spread,
         score, regime, factors_used),
    )
    logger.info(
        "macro_regime %s: score=%d/%d → %s", as_of_date, score, factors_used, regime
    )
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Private helpers
# ─────────────────────────────────────────────────────────────────────────────

def _score(condition: bool) -> int:
    return 1 if condition else 0


def _latest_price(ticker: str, as_of_date: str) -> float | None:
    row = connection.fetchone(
        "SELECT adj_close FROM prices WHERE ticker=? AND date<=? ORDER BY date DESC LIMIT 1",
        (ticker, as_of_date),
    )
    return row["adj_close"] if row else None


def _rolling_mean(ticker: str, as_of_date: str, window: int) -> float | None:
    """Fetch the last (window + 10) rows and return the rolling mean at the last bar."""
    rows = connection.fetchall(
        "SELECT adj_close FROM prices WHERE ticker=? AND date<=? ORDER BY date DESC LIMIT ?",
        (ticker, as_of_date, window + 10),
    )
    if len(rows) < window:
        return None
    prices = [r["adj_close"] for r in reversed(rows)]
    ma = pd.Series(prices).rolling(window).mean()
    val = ma.iloc[-1]
    return round(float(val), 4) if not pd.isna(val) else None


def _breadth_pct(as_of_date: str) -> float | None:
    """Return % of S&P 500 stocks above their 50MA from security_trend for as_of_date."""
    row = connection.fetchone(
        "SELECT COUNT(*) AS total, SUM(above_50ma) AS above FROM security_trend WHERE date=?",
        (as_of_date,),
    )
    if not row or not row["total"]:
        return None
    return round(row["above"] / row["total"] * 100, 2)
