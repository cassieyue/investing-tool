"""
Unit tests for portfolio/position_sizing.py.
Covers: weight validation, share/stop-loss math, stop-loss flagging, and
rebalance-drift flagging.
"""
from unittest.mock import patch

import pytest

import config
from db import connection
from portfolio import position_sizing

ALLOC = "test_alloc"
AS_OF = "2026-07-06"


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _insert_security(ticker: str) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO securities "
        "(ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,1,'2026-01-01','2026-01-01')",
        (ticker, ticker, "equity"),
    )


def _insert_price(ticker: str, price_date: str, price: float) -> None:
    _insert_security(ticker)
    connection.execute(
        "INSERT OR REPLACE INTO prices "
        "(ticker, date, open, high, low, close, adj_close, volume) "
        "VALUES (?,?,?,?,?,?,?,0)",
        (ticker, price_date, price, price, price, price, price),
    )


# ─────────────────────────────────────────────────────────────────────────────
# build_allocation
# ─────────────────────────────────────────────────────────────────────────────

def test_build_allocation_rejects_weights_not_summing_to_one(tmp_db):
    with pytest.raises(ValueError):
        position_sizing.build_allocation(ALLOC, {"AAA": 0.5, "BBB": 0.3}, 40_000, AS_OF)


def test_build_allocation_computes_shares_and_stop_loss(tmp_db):
    """$10,000 at 25% weight into a $100 stock, 25% stop -> 25 shares, stop at $75."""
    _insert_price("AAA", AS_OF, 100.0)
    _insert_price("BBB", AS_OF, 50.0)

    positions = position_sizing.build_allocation(
        ALLOC, {"AAA": 0.25, "BBB": 0.75}, 40_000, AS_OF, stop_loss_pct=0.25,
    )

    aaa = next(p for p in positions if p["ticker"] == "AAA")
    assert aaa["dollar_amount"] == pytest.approx(10_000)
    assert aaa["shares"] == pytest.approx(100.0)
    assert aaa["stop_loss_price"] == pytest.approx(75.0)


def test_build_allocation_uses_latest_price_at_or_before_as_of(tmp_db):
    """No price on AS_OF itself (e.g. weekend) -> falls back to most recent prior close."""
    _insert_price("AAA", "2026-07-02", 200.0)
    _insert_price("BBB", "2026-07-02", 50.0)

    positions = position_sizing.build_allocation(ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF)
    aaa = next(p for p in positions if p["ticker"] == "AAA")
    assert aaa["entry_price"] == pytest.approx(200.0)


def test_build_allocation_skips_ticker_with_no_price(tmp_db):
    _insert_price("AAA", AS_OF, 100.0)
    # BBB has no price data at all
    _insert_security("BBB")

    positions = position_sizing.build_allocation(ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF)
    assert len(positions) == 1
    assert positions[0]["ticker"] == "AAA"


def test_build_allocation_persists_to_db(tmp_db):
    _insert_price("AAA", AS_OF, 100.0)
    _insert_price("BBB", AS_OF, 50.0)
    position_sizing.build_allocation(ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF)

    row = connection.fetchone(
        "SELECT * FROM portfolio_positions WHERE allocation_name=? AND ticker='AAA'", (ALLOC,)
    )
    assert row["status"] == "open"
    assert row["entry_price"] == pytest.approx(100.0)


# ─────────────────────────────────────────────────────────────────────────────
# check_positions
# ─────────────────────────────────────────────────────────────────────────────

def test_check_positions_flags_stop_loss_breach(tmp_db):
    _insert_price("AAA", AS_OF, 100.0)
    _insert_price("BBB", AS_OF, 50.0)
    position_sizing.build_allocation(ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF, stop_loss_pct=0.25)

    # AAA drops to $70, below its $75 stop
    later = "2026-08-01"
    _insert_price("AAA", later, 70.0)
    _insert_price("BBB", later, 50.0)

    result = position_sizing.check_positions(ALLOC, later)
    assert "AAA" in result["stop_loss_flags"]
    assert "BBB" not in result["stop_loss_flags"]


def test_check_positions_no_stop_loss_flag_above_threshold(tmp_db):
    _insert_price("AAA", AS_OF, 100.0)
    _insert_price("BBB", AS_OF, 50.0)
    position_sizing.build_allocation(ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF, stop_loss_pct=0.25)

    later = "2026-08-01"
    _insert_price("AAA", later, 80.0)  # above $75 stop
    _insert_price("BBB", later, 50.0)

    result = position_sizing.check_positions(ALLOC, later)
    assert result["stop_loss_flags"] == []


def test_check_positions_flags_rebalance_drift(tmp_db):
    """Equal-weight 50/50 pair; AAA triples while BBB is flat -> AAA drifts >20% band."""
    _insert_price("AAA", AS_OF, 100.0)
    _insert_price("BBB", AS_OF, 100.0)
    position_sizing.build_allocation(
        ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF, rebalance_band_pct=0.20,
    )

    later = "2026-08-01"
    _insert_price("AAA", later, 300.0)  # value triples -> now dominates weight
    _insert_price("BBB", later, 100.0)

    result = position_sizing.check_positions(ALLOC, later)
    flagged_tickers = [f["ticker"] for f in result["rebalance_flags"]]
    assert "AAA" in flagged_tickers
    trim_flag = next(f for f in result["rebalance_flags"] if f["ticker"] == "AAA")
    assert trim_flag["action"] == "trim"


def test_check_positions_no_rebalance_flag_within_band(tmp_db):
    _insert_price("AAA", AS_OF, 100.0)
    _insert_price("BBB", AS_OF, 100.0)
    position_sizing.build_allocation(
        ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF, rebalance_band_pct=0.20,
    )

    later = "2026-08-01"
    _insert_price("AAA", later, 105.0)  # small drift, within band
    _insert_price("BBB", later, 100.0)

    result = position_sizing.check_positions(ALLOC, later)
    assert result["rebalance_flags"] == []


def test_check_positions_empty_allocation_returns_empty_lists(tmp_db):
    result = position_sizing.check_positions("nonexistent_alloc", AS_OF)
    assert result == {"positions": [], "stop_loss_flags": [], "rebalance_flags": []}


# ─────────────────────────────────────────────────────────────────────────────
# close_position
# ─────────────────────────────────────────────────────────────────────────────

def test_close_position_updates_status_and_price(tmp_db):
    _insert_price("AAA", AS_OF, 100.0)
    _insert_price("BBB", AS_OF, 50.0)
    position_sizing.build_allocation(ALLOC, {"AAA": 0.5, "BBB": 0.5}, 10_000, AS_OF)

    position_sizing.close_position(ALLOC, "AAA", "2026-08-01", 70.0, status="stopped_out")

    row = connection.fetchone(
        "SELECT * FROM portfolio_positions WHERE allocation_name=? AND ticker='AAA'", (ALLOC,)
    )
    assert row["status"] == "stopped_out"
    assert row["closed_price"] == pytest.approx(70.0)
    assert row["closed_date"] == "2026-08-01"
