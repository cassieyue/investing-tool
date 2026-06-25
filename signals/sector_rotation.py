"""
Sector rotation scoring.
Ranks all 11 GICS sectors by weighted relative-strength vs SPY.

RS ratio formula (per window n):
  rs_n = (etf_today / etf_n_days_ago) / (spy_today / spy_n_days_ago)

Composite score:
  score = 0.5 * rs_4w + 0.3 * rs_13w + 0.2 * rs_26w

rank_change = prior_rank - current_rank  (positive = improved position)
"""
import logging

from db import connection
import config

logger = logging.getLogger(__name__)

_MIN_ROWS = config.RS_WINDOWS["26w"] + 1  # 131 — enough for the longest window


def compute(as_of_date: str) -> list[dict]:
    """
    Rank 11 sectors by composite RS score for as_of_date. Upserts into sector_ranks.
    Returns list of dicts sorted by rank ascending (rank 1 = strongest sector).
    """
    spy_prices = _price_history("SPY", as_of_date, _MIN_ROWS + 10)
    if len(spy_prices) < _MIN_ROWS:
        logger.warning("sector_rotation: insufficient SPY data for %s", as_of_date)
        return []

    sectors = []
    for sector, etf_ticker in config.SECTOR_ETFS.items():
        etf_prices = _price_history(etf_ticker, as_of_date, _MIN_ROWS + 10)
        if len(etf_prices) < _MIN_ROWS:
            logger.warning(
                "sector_rotation: insufficient data for %s (%s) on %s — skipping",
                sector, etf_ticker, as_of_date,
            )
            continue

        rs_4w  = _rs_ratio(etf_prices, spy_prices, config.RS_WINDOWS["4w"])
        rs_13w = _rs_ratio(etf_prices, spy_prices, config.RS_WINDOWS["13w"])
        rs_26w = _rs_ratio(etf_prices, spy_prices, config.RS_WINDOWS["26w"])

        if None in (rs_4w, rs_13w, rs_26w):
            continue

        composite = round(
            config.RS_WEIGHTS["4w"]  * rs_4w +
            config.RS_WEIGHTS["13w"] * rs_13w +
            config.RS_WEIGHTS["26w"] * rs_26w,
            6,
        )
        sectors.append({
            "sector":          sector,
            "rs_4w":           round(rs_4w,  4),
            "rs_13w":          round(rs_13w, 4),
            "rs_26w":          round(rs_26w, 4),
            "composite_score": composite,
        })

    sectors.sort(key=lambda x: x["composite_score"], reverse=True)
    for i, s in enumerate(sectors):
        s["rank"] = i + 1

    prior_ranks = _get_prior_ranks([s["sector"] for s in sectors], as_of_date)
    for s in sectors:
        prior = prior_ranks.get(s["sector"])
        s["rank_change"] = (prior - s["rank"]) if prior is not None else None

    for s in sectors:
        connection.execute(
            """INSERT OR REPLACE INTO sector_ranks
               (date, sector, rs_4w, rs_13w, rs_26w, composite_score, rank, rank_change)
               VALUES (?,?,?,?,?,?,?,?)""",
            (as_of_date, s["sector"], s["rs_4w"], s["rs_13w"], s["rs_26w"],
             s["composite_score"], s["rank"], s["rank_change"]),
        )

    logger.info("sector_rotation %s: ranked %d sectors", as_of_date, len(sectors))
    return sectors


# ─────────────────────────────────────────────────────────────────────────────
# Private helpers
# ─────────────────────────────────────────────────────────────────────────────

def _price_history(ticker: str, as_of_date: str, days: int) -> list[float]:
    """Return up to `days` most-recent adj_close values, sorted oldest → newest."""
    rows = connection.fetchall(
        "SELECT adj_close FROM prices WHERE ticker=? AND date<=? ORDER BY date DESC LIMIT ?",
        (ticker, as_of_date, days),
    )
    return [r["adj_close"] for r in reversed(rows)]


def _rs_ratio(
    etf_prices: list[float],
    spy_prices: list[float],
    lookback: int,
) -> float | None:
    """
    RS ratio for a given lookback in trading days.
    Requires len(prices) > lookback so index [-1 - lookback] is valid.
    Returns None if denominator is zero or data is insufficient.
    """
    if len(etf_prices) <= lookback or len(spy_prices) <= lookback:
        return None
    etf_now,  etf_then  = etf_prices[-1],  etf_prices[-1 - lookback]
    spy_now,  spy_then  = spy_prices[-1],  spy_prices[-1 - lookback]
    if etf_then == 0 or spy_then == 0 or spy_now == 0:
        return None
    return (etf_now / etf_then) / (spy_now / spy_then)


def _get_prior_ranks(sectors: list[str], as_of_date: str) -> dict[str, int]:
    """Fetch the most recent rank for each sector strictly before as_of_date."""
    prior = {}
    for sector in sectors:
        row = connection.fetchone(
            """SELECT rank FROM sector_ranks
               WHERE sector=? AND date<? ORDER BY date DESC LIMIT 1""",
            (sector, as_of_date),
        )
        if row:
            prior[sector] = row["rank"]
    return prior
