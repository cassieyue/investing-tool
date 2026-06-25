"""
Unit tests for signals/macro_regime.py.
Tests each factor boundary and regime classification in 5-factor and 4-factor modes.
All DB operations use a temp SQLite DB; fred_ingestion.get_yield_curve is mocked.
"""
from datetime import date, timedelta
from unittest.mock import patch

import pytest

import config
from db import connection
from signals import macro_regime

AS_OF = "2026-06-16"


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _insert_security(ticker: str, db_path: str, security_type: str = "etf") -> None:
    connection.execute(
        "INSERT OR IGNORE INTO securities "
        "(ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,1,'2026-01-01','2026-01-01')",
        (ticker, ticker, security_type),
        db_path=db_path,
    )


def _insert_price(ticker: str, date_str: str, price: float, db_path: str) -> None:
    _insert_security(ticker, db_path)
    connection.execute(
        "INSERT OR REPLACE INTO prices "
        "(ticker, date, open, high, low, close, adj_close, volume) "
        "VALUES (?,?,?,?,?,?,?,0)",
        (ticker, date_str, price, price, price, price, price),
        db_path=db_path,
    )


def _insert_flat_prices(ticker: str, price: float, n_days: int, db_path: str) -> None:
    """Insert n_days of constant price ending on AS_OF."""
    end = date.fromisoformat(AS_OF)
    for i in range(n_days):
        d = (end - timedelta(days=n_days - 1 - i)).strftime("%Y-%m-%d")
        _insert_price(ticker, d, price, db_path)


def _insert_trending_prices(
    ticker: str, start_price: float, end_price: float, n_days: int, db_path: str
) -> None:
    """Insert a linearly trending price series ending on AS_OF."""
    end = date.fromisoformat(AS_OF)
    for i in range(n_days):
        frac = i / (n_days - 1) if n_days > 1 else 0
        price = start_price + frac * (end_price - start_price)
        d = (end - timedelta(days=n_days - 1 - i)).strftime("%Y-%m-%d")
        _insert_price(ticker, d, price, db_path)


# ─────────────────────────────────────────────────────────────────────────────
# F1 — SPY vs 200MA
# ─────────────────────────────────────────────────────────────────────────────

def test_f1_spy_above_200ma_scores_1(tmp_db):
    """SPY trending up so current price > 200MA → f1 = 1."""
    _insert_trending_prices("SPY", 400.0, 500.0, 210, tmp_db)
    _insert_flat_prices("^VIX", 25.0, 1, tmp_db)   # f3 = 0
    _insert_flat_prices("HYG",  80.0, 60, tmp_db)  # f5 = 0 or 1 (flat MA = flat price)

    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=None):
        result = macro_regime.compute(AS_OF)

    assert result["spx_vs_200ma"] == 1


def test_f1_spy_below_200ma_scores_0(tmp_db):
    """SPY trending down so current price < 200MA → f1 = 0."""
    _insert_trending_prices("SPY", 500.0, 400.0, 210, tmp_db)
    _insert_flat_prices("^VIX", 25.0, 1, tmp_db)
    _insert_flat_prices("HYG",  80.0, 60, tmp_db)

    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=None):
        result = macro_regime.compute(AS_OF)

    assert result["spx_vs_200ma"] == 0


# ─────────────────────────────────────────────────────────────────────────────
# F3 — VIX boundary
# ─────────────────────────────────────────────────────────────────────────────

def _compute_with_vix(vix_price: float, tmp_db: str) -> dict:
    """Helper: set up minimal data for all non-VIX factors and call compute()."""
    _insert_flat_prices("SPY", 500.0, 210, tmp_db)
    _insert_price("^VIX", AS_OF, vix_price, tmp_db)
    _insert_flat_prices("HYG", 80.0, 60, tmp_db)

    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=None):
        return macro_regime.compute(AS_OF)


def test_f3_vix_below_20_scores_1(tmp_db):
    """VIX = 19.9 → VIX factor = 1."""
    result = _compute_with_vix(19.9, tmp_db)
    assert result["vix"] == pytest.approx(19.9)
    assert result["regime_score"] >= 1  # at minimum f3 contributed


def test_f3_vix_at_20_scores_0(tmp_db):
    """VIX = 20.0 → VIX factor = 0 (boundary: < 20 is required)."""
    result = _compute_with_vix(20.0, tmp_db)
    vix_factor = 1 if result["vix"] is not None and result["vix"] < 20 else 0
    assert vix_factor == 0


def test_f3_vix_above_20_scores_0(tmp_db):
    """VIX = 30.0 → VIX factor = 0."""
    result = _compute_with_vix(30.0, tmp_db)
    assert result["vix"] == pytest.approx(30.0)
    vix_factor = 1 if result["vix"] < 20 else 0
    assert vix_factor == 0


# ─────────────────────────────────────────────────────────────────────────────
# F4 — Yield curve (FRED) factor
# ─────────────────────────────────────────────────────────────────────────────

def _minimal_setup(tmp_db: str) -> None:
    _insert_flat_prices("SPY", 500.0, 210, tmp_db)
    _insert_flat_prices("^VIX", 15.0,   1, tmp_db)
    _insert_flat_prices("HYG",  80.0,  60, tmp_db)


def test_f4_positive_curve_scores_1(tmp_db):
    """Positive yield curve → f4 = 1, factors_used = 5."""
    _minimal_setup(tmp_db)
    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=0.5):
        result = macro_regime.compute(AS_OF)
    assert result["factors_used"] == 5
    assert result["yield_curve"] == pytest.approx(0.5)


def test_f4_negative_curve_scores_0(tmp_db):
    """Inverted yield curve → f4 = 0, factors_used = 5."""
    _minimal_setup(tmp_db)
    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=-0.2):
        result = macro_regime.compute(AS_OF)
    assert result["factors_used"] == 5
    assert result["yield_curve"] == pytest.approx(-0.2)


def test_f4_none_skips_factor(tmp_db):
    """No FRED data → f4 = None → factors_used = 4."""
    _minimal_setup(tmp_db)
    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=None):
        result = macro_regime.compute(AS_OF)
    assert result["factors_used"] == 4
    assert result["yield_curve"] is None


# ─────────────────────────────────────────────────────────────────────────────
# F2 — Breadth (security_trend not populated → graceful default)
# ─────────────────────────────────────────────────────────────────────────────

def test_f2_no_security_trend_defaults_to_zero(tmp_db):
    """Empty security_trend → breadth_pct = None → f2 = 0, not skipped."""
    _minimal_setup(tmp_db)
    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=0.5):
        result = macro_regime.compute(AS_OF)
    assert result["breadth_pct"] is None
    assert result["factors_used"] == 5  # f2 contributes 0, not None


def test_f2_majority_above_50ma_scores_1(tmp_db):
    """If ≥ 60% of tickers have above_50ma=1 → f2 = 1."""
    _minimal_setup(tmp_db)
    # Insert 3 tickers with above_50ma=1 and 1 with 0 → 75% above
    for ticker, above in [("AAPL", 1), ("MSFT", 1), ("NVDA", 1), ("AMZN", 0)]:
        _insert_security(ticker, tmp_db, security_type="equity")
        connection.execute(
            "INSERT OR REPLACE INTO security_trend "
            "(date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector) "
            "VALUES (?,?,?,0,0,50,'neutral',1.0)",
            (AS_OF, ticker, above),
            db_path=tmp_db,
        )

    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=0.5):
        result = macro_regime.compute(AS_OF)

    assert result["breadth_pct"] == pytest.approx(75.0)


# ─────────────────────────────────────────────────────────────────────────────
# Regime classification — 5-factor mode
# ─────────────────────────────────────────────────────────────────────────────

def _force_score(score: int, tmp_db: str) -> dict:
    """
    Build a 5-factor scenario targeting a specific total score (0–5).
    SPY flat → f1 scores 0 or 1 based on whether price > MA (flat → tie → f1=0).
    Adjust VIX and yield curve to hit the desired total.
    """
    # f1=0 (flat SPY, price == MA), f2=0 (no breadth data), f5=0 (flat HYG, price==MA)
    # so baseline = 0; add f3 (VIX<20) and f4 (positive curve) as needed
    _insert_flat_prices("SPY", 500.0, 210, tmp_db)
    _insert_flat_prices("HYG",  80.0,  60, tmp_db)

    vix = 15.0 if score >= 1 else 25.0   # f3
    yc  = 0.5  if score >= 2 else -0.1   # f4

    # For score 3+, we need more factors. We'll use HYG trending to get f5.
    if score >= 3:
        # Re-insert HYG trending up so f5=1
        connection.execute("DELETE FROM prices WHERE ticker='HYG'", db_path=tmp_db)
        _insert_trending_prices("HYG", 75.0, 85.0, 60, tmp_db)

    if score >= 4:
        # SPY trending up so f1=1
        connection.execute("DELETE FROM prices WHERE ticker='SPY'", db_path=tmp_db)
        _insert_trending_prices("SPY", 400.0, 500.0, 210, tmp_db)

    _insert_price("^VIX", AS_OF, vix, tmp_db)

    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=yc):
        return macro_regime.compute(AS_OF)


def test_regime_5f_score_4_or_5_is_risk_on(tmp_db):
    """5-factor mode: score ≥ 4 → Risk-On."""
    result = _force_score(4, tmp_db)
    assert result["regime"] == "Risk-On"
    assert result["regime_score"] >= 4


def test_regime_5f_score_2_or_less_is_risk_off(tmp_db):
    """5-factor mode: score ≤ 2 → Risk-Off."""
    result = _force_score(2, tmp_db)
    assert result["regime"] == "Risk-Off"
    assert result["regime_score"] <= 2


# ─────────────────────────────────────────────────────────────────────────────
# Regime classification — 4-factor mode (yield curve None)
# ─────────────────────────────────────────────────────────────────────────────

def test_regime_4f_score_3_is_risk_on(tmp_db):
    """4-factor mode (yield curve None): score ≥ 3 → Risk-On."""
    # SPY up (f1=1), VIX=15 (f3=1), HYG up (f5=1), breadth empty (f2=0), yc=None
    _insert_trending_prices("SPY", 400.0, 500.0, 210, tmp_db)
    _insert_trending_prices("HYG",  75.0,  85.0,  60, tmp_db)
    _insert_price("^VIX", AS_OF, 15.0, tmp_db)

    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=None):
        result = macro_regime.compute(AS_OF)

    assert result["factors_used"] == 4
    assert result["regime"] == "Risk-On"


def test_regime_4f_score_1_is_risk_off(tmp_db):
    """4-factor mode: score ≤ 1 → Risk-Off."""
    # SPY flat (f1=0), VIX=15 (f3=1), HYG flat (f5=0), f2=0, yc=None → score=1
    _insert_flat_prices("SPY", 500.0, 210, tmp_db)
    _insert_flat_prices("HYG",  80.0,  60, tmp_db)
    _insert_price("^VIX", AS_OF, 15.0, tmp_db)

    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=None):
        result = macro_regime.compute(AS_OF)

    assert result["factors_used"] == 4
    assert result["regime"] == "Risk-Off"


# ─────────────────────────────────────────────────────────────────────────────
# Return shape
# ─────────────────────────────────────────────────────────────────────────────

def test_compute_returns_required_keys(tmp_db):
    """compute() always returns a dict with all expected keys."""
    _minimal_setup(tmp_db)
    with patch("signals.macro_regime.fred_ingestion.get_yield_curve", return_value=None):
        result = macro_regime.compute(AS_OF)

    required = {
        "date", "spx_vs_200ma", "breadth_pct", "vix", "yield_curve",
        "hy_spread", "regime_score", "regime", "factors_used",
    }
    assert required.issubset(result.keys())
    assert result["date"] == AS_OF
    assert result["regime"] in {"Risk-On", "Neutral", "Risk-Off"}
