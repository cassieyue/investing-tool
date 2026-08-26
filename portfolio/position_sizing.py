"""
Position-sizing model for a named allocation (a basket of tickers with target weights).

build_allocation() prices an allocation against latest close and stores it in
portfolio_positions. check_positions() re-prices open positions as of a later
date and flags two independent conditions:
  - stop_loss: current price has fallen through stop_loss_price
  - rebalance: current weight has drifted beyond rebalance_band_pct (relative)
    from target_weight

This module only computes and flags — it does not place trades.
"""
import logging

from db import connection

logger = logging.getLogger(__name__)


def build_allocation(
    allocation_name: str,
    weights: dict[str, float],
    total_capital: float,
    as_of_date: str,
    stop_loss_pct: float = 0.25,
    rebalance_band_pct: float = 0.20,
) -> list[dict]:
    """
    Price a target-weight allocation against latest close as of as_of_date and
    store it in portfolio_positions. Weights must sum to ~1.0 (+/- 0.5%).
    Returns the list of position dicts written.
    """
    total_weight = sum(weights.values())
    if abs(total_weight - 1.0) > 0.005:
        raise ValueError(f"weights must sum to 1.0, got {total_weight:.4f}")

    positions = []
    for ticker, weight in weights.items():
        price = _latest_price(ticker, as_of_date)
        if price is None:
            logger.warning("build_allocation: no price for %s as of %s — skipping", ticker, as_of_date)
            continue

        dollar_amount = round(total_capital * weight, 2)
        shares = round(dollar_amount / price, 4)
        stop_loss_price = round(price * (1 - stop_loss_pct), 2)

        connection.execute(
            """INSERT OR REPLACE INTO portfolio_positions
               (allocation_name, ticker, target_weight, entry_date, entry_price,
                shares, dollar_amount, stop_loss_pct, stop_loss_price,
                rebalance_band_pct, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,'open')""",
            (allocation_name, ticker, weight, as_of_date, price,
             shares, dollar_amount, stop_loss_pct, stop_loss_price,
             rebalance_band_pct),
        )
        positions.append({
            "ticker": ticker,
            "target_weight": weight,
            "entry_price": price,
            "shares": shares,
            "dollar_amount": dollar_amount,
            "stop_loss_price": stop_loss_price,
        })

    logger.info("build_allocation %s: %d positions, $%.2f total", allocation_name, len(positions), total_capital)
    return positions


def check_positions(allocation_name: str, as_of_date: str) -> dict:
    """
    Re-price all open positions in allocation_name as of as_of_date.
    Returns {positions: [...], stop_loss_flags: [...], rebalance_flags: [...]}.
    Each position dict includes current_price, current_value, current_weight, drift_pct.
    """
    rows = connection.fetchall(
        """SELECT ticker, target_weight, entry_price, shares, dollar_amount,
                  stop_loss_price, rebalance_band_pct
           FROM portfolio_positions
           WHERE allocation_name=? AND status='open'""",
        (allocation_name,),
    )
    if not rows:
        return {"positions": [], "stop_loss_flags": [], "rebalance_flags": []}

    priced = []
    for row in rows:
        price = _latest_price(row["ticker"], as_of_date)
        if price is None:
            logger.warning("check_positions: no price for %s as of %s — skipping", row["ticker"], as_of_date)
            continue
        priced.append({**dict(row), "current_price": price, "current_value": price * row["shares"]})

    total_value = sum(p["current_value"] for p in priced)
    stop_loss_flags = []
    rebalance_flags = []

    for p in priced:
        p["current_weight"] = round(p["current_value"] / total_value, 4) if total_value else 0.0
        p["drift_pct"] = round(
            (p["current_weight"] - p["target_weight"]) / p["target_weight"], 4
        ) if p["target_weight"] else 0.0

        if p["current_price"] <= p["stop_loss_price"]:
            stop_loss_flags.append(p["ticker"])
        if abs(p["drift_pct"]) > p["rebalance_band_pct"]:
            rebalance_flags.append({
                "ticker": p["ticker"],
                "action": "trim" if p["drift_pct"] > 0 else "add",
                "current_weight": p["current_weight"],
                "target_weight": p["target_weight"],
            })

    return {"positions": priced, "stop_loss_flags": stop_loss_flags, "rebalance_flags": rebalance_flags}


def close_position(allocation_name: str, ticker: str, closed_date: str, closed_price: float, status: str = "closed") -> None:
    """Mark a position closed or stopped_out. Does not place any trade."""
    connection.execute(
        """UPDATE portfolio_positions
           SET status=?, closed_date=?, closed_price=?
           WHERE allocation_name=? AND ticker=?""",
        (status, closed_date, closed_price, allocation_name, ticker),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _latest_price(ticker: str, as_of_date: str) -> float | None:
    row = connection.fetchone(
        "SELECT adj_close FROM prices WHERE ticker=? AND date<=? ORDER BY date DESC LIMIT 1",
        (ticker, as_of_date),
    )
    return row["adj_close"] if row else None
