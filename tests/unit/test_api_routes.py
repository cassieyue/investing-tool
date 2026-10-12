"""Unit tests for api/routes.py — the iOS app's read-only JSON API."""
from unittest.mock import patch

import pytest

import config
from api import routes
from db import connection


@pytest.fixture
def db(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    with patch.object(config, "DB_PATH", db_path):
        yield db_path


def _seed_security(db_path, ticker, name=None, sector="Technology", active=1):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',?,'2026-01-01','2026-01-01')",
        (ticker, name or ticker, sector, active), db_path=db_path,
    )


def _get(path, query=""):
    return routes.handle("GET", path, query)


def test_health():
    assert _get("/health") == (200, {"ok": True})


def test_unknown_path_is_404(db):
    assert _get("/nope") == (404, {"error": "not found: /nope"})


def test_non_get_is_405():
    assert routes.handle("POST", "/market", "") == (405, {"error": "method not allowed: POST"})


def test_market_on_empty_db(db):
    assert _get("/market") == (200, {
        "macro": None,
        "sectors": [],
        "sector_date": None,
        "screener": {"profile": "growth_momentum", "run_date": None, "shortlist": []},
        "jobs": [],
        "undelivered_alerts": 0,
    })


def test_market_with_data(db):
    connection.execute(
        "INSERT INTO macro_signals (date, spx_vs_200ma, vix, yield_curve, regime_score, regime, factors_used) "
        "VALUES ('2026-09-07', 1, 15.3, 1.25, 3, 'Neutral', 5)", db_path=db,
    )
    for rank, sector in enumerate(["Tech", "Energy", "Health", "Comms", "Industrials", "Utilities"], start=1):
        connection.execute(
            "INSERT INTO sector_ranks (date, sector, composite_score, rank, rank_change) VALUES (?,?,?,?,?)",
            ("2026-09-07", sector, 1.0 / rank, rank, rank - 3), db_path=db,
        )
    connection.execute(
        "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) VALUES (?,?,?,?)",
        ("2026-09-07", "growth_momentum", '[{"ticker": "NVDA", "composite_score": 0.9, "rsi": 61}]',
         "2026-09-07T11:00:00Z"), db_path=db,
    )
    for job, run_date, status in [("nightly", "2026-09-06", "success"),
                                  ("nightly", "2026-09-07", "partial"),
                                  ("weekly", "2026-09-07", "success")]:
        connection.execute(
            "INSERT INTO job_log (job_name, run_date, status) VALUES (?,?,?)", (job, run_date, status), db_path=db,
        )
    for delivered in (0, 0, 1):
        connection.execute(
            "INSERT INTO alerts (date, alert_type, message, delivered) VALUES ('2026-09-07','data_gap','x',?)",
            (delivered,), db_path=db,
        )

    status, body = _get("/market")

    assert status == 200
    assert body["macro"]["regime"] == "Neutral"
    assert body["macro"]["regime_score"] == 3
    assert [s["sector"] for s in body["sectors"]] == ["Tech", "Energy", "Health", "Comms", "Industrials"]
    assert body["sectors"][0] == {"sector": "Tech", "rank": 1, "rank_change": -2, "composite_score": 1.0}
    assert body["sector_date"] == "2026-09-07"
    assert body["screener"] == {
        "profile": "growth_momentum",
        "run_date": "2026-09-07",
        "shortlist": [{"ticker": "NVDA", "composite_score": 0.9}],
    }
    assert body["jobs"] == [
        {"job_name": "nightly", "run_date": "2026-09-07", "status": "partial"},
        {"job_name": "weekly", "run_date": "2026-09-07", "status": "success"},
    ]
    assert body["undelivered_alerts"] == 2


def _seed_search_universe(db):
    _seed_security(db, "NVDA", "NVIDIA Corp")
    _seed_security(db, "NVO", "Novo Nordisk")
    _seed_security(db, "CNVS", "Canvas Bio")
    _seed_security(db, "OLDNV", "Nvidia Legacy", active=0)


def test_search_orders_exact_then_prefix_then_name(db):
    _seed_search_universe(db)
    status, body = _get("/tickers", "q=nv")
    assert status == 200
    assert [r["ticker"] for r in body] == ["NVDA", "NVO", "CNVS"]
    assert body[0] == {"ticker": "NVDA", "name": "NVIDIA Corp", "sector": "Technology", "security_type": "equity"}
    assert [r["ticker"] for r in _get("/tickers", "q=NVO")[1]][0] == "NVO"


def test_search_decodes_url_encoding(db):
    _seed_search_universe(db)
    assert [r["ticker"] for r in _get("/tickers", "q=NVIDIA%20Corp")[1]] == ["NVDA"]


def test_search_treats_wildcards_literally(db):
    _seed_search_universe(db)
    assert _get("/tickers", "q=%25") == (200, [])
    assert _get("/tickers", "q=_") == (200, [])


def test_search_empty_query_returns_nothing(db):
    _seed_search_universe(db)
    assert _get("/tickers", "") == (200, [])
    assert _get("/tickers", "q=%20%20") == (200, [])


def test_search_caps_at_25(db):
    for i in range(30):
        _seed_security(db, f"A{i:02d}")
    assert len(_get("/tickers", "q=A")[1]) == 25


def test_ticker_detail(db):
    _seed_security(db, "NVDA", "NVIDIA Corp")
    connection.execute(
        "INSERT INTO security_trend (date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector) "
        "VALUES ('2026-09-07','NVDA',1,1,1,61.5,'bullish',1.2)", db_path=db,
    )
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date, revenue, pe_ttm) "
        "VALUES ('NVDA','TTM','ttm','2026-08-27',1.5e11,45.0)", db_path=db,
    )
    connection.execute(
        "INSERT INTO theses (ticker, date, signal_hash, thesis_text) VALUES ('NVDA','2026-09-07','h1','Strong.')",
        db_path=db,
    )

    status, body = _get("/tickers/NVDA")

    assert status == 200
    assert body["ticker"] == "NVDA"
    assert body["name"] == "NVIDIA Corp"
    assert body["sector"] == "Technology"
    assert body["signals"]["rsi"] == 61.5
    assert body["signals"]["macd_signal"] == "bullish"
    assert body["financials"]["pe_ttm"] == 45.0
    assert body["thesis"] == {"date": "2026-09-07", "thesis_text": "Strong."}


def test_ticker_detail_lowercase_path(db):
    _seed_security(db, "NVDA", "NVIDIA Corp")
    status, body = _get("/tickers/nvda")
    assert status == 200
    assert body["ticker"] == "NVDA"


def test_ticker_detail_without_data_has_nulls(db):
    _seed_security(db, "NVDA")
    _, body = _get("/tickers/NVDA")
    assert body["signals"] is None
    assert body["financials"] is None
    assert body["thesis"] is None


def test_ticker_detail_unknown_is_404(db):
    assert _get("/tickers/ZZZZ") == (404, {"error": "unknown ticker: ZZZZ"})


@pytest.mark.parametrize("raw", ["BAD$", "1ABC", "ABCDEFGHIJK"])
def test_ticker_detail_invalid_is_400(db, raw):
    status, body = _get(f"/tickers/{raw}")
    assert status == 400
    assert body == {"error": f"invalid ticker: {raw}"}


def _seed_prices(db):
    _seed_security(db, "NVDA")
    for date, close, adj in [("2026-10-07", 100.0, 100.0), ("2026-10-08", None, 101.0), ("2026-10-09", 102.0, 102.0)]:
        connection.execute(
            "INSERT INTO prices (ticker, date, close, adj_close) VALUES ('NVDA',?,?,?)", (date, close, adj), db_path=db,
        )


def test_prices_oldest_first_with_adj_close_fallback(db):
    _seed_prices(db)
    assert _get("/tickers/NVDA/prices", "days=2") == (200, [
        {"date": "2026-10-08", "close": 101.0},
        {"date": "2026-10-09", "close": 102.0},
    ])


def test_prices_default_days_returns_all_when_fewer(db):
    _seed_prices(db)
    assert len(_get("/tickers/NVDA/prices")[1]) == 3


@pytest.mark.parametrize("days", ["abc", "0", "1261", "-5"])
def test_prices_invalid_days_is_400(db, days):
    _seed_prices(db)
    assert _get("/tickers/NVDA/prices", f"days={days}") == (400, {"error": "days must be an integer from 1 to 1260"})


def test_prices_unknown_ticker_is_404(db):
    assert _get("/tickers/ZZZZ/prices")[0] == 404


def test_prices_none_yet_is_empty(db):
    _seed_security(db, "NVDA")
    assert _get("/tickers/NVDA/prices") == (200, [])


def _seed_position(db, allocation, ticker, entry_price, shares, stop, status="open", weight=0.5):
    connection.execute(
        "INSERT INTO portfolio_positions (allocation_name, ticker, target_weight, entry_date, entry_price, shares, "
        "dollar_amount, stop_loss_pct, stop_loss_price, rebalance_band_pct, status) "
        "VALUES (?,?,?,'2026-07-01',?,?,?,0.25,?,0.2,?)",
        (allocation, ticker, weight, entry_price, shares, entry_price * shares, stop, status), db_path=db,
    )


def test_positions_empty(db):
    assert _get("/positions") == (200, {"allocations": []})


def test_positions_pnl_and_missing_price(db):
    for t in ("NVDA", "MU", "QCOM"):
        _seed_security(db, t)
    _seed_position(db, "ai_infra", "NVDA", 100.0, 10, 75.0, weight=0.6)
    _seed_position(db, "ai_infra", "MU", 50.0, 4, 40.0, weight=0.4)
    _seed_position(db, "ai_infra", "QCOM", 10.0, 1, 8.0, status="closed")
    for date, close in [("2026-10-08", 110.0), ("2026-10-09", 120.0)]:
        connection.execute(
            "INSERT INTO prices (ticker, date, close, adj_close) VALUES ('NVDA',?,?,?)", (date, close, close), db_path=db,
        )

    status, body = _get("/positions")

    assert status == 200
    [alloc] = body["allocations"]
    assert alloc["name"] == "ai_infra"
    assert [p["ticker"] for p in alloc["positions"]] == ["NVDA", "MU"]
    nvda, mu = alloc["positions"]
    assert nvda["last_close"] == 120.0
    assert nvda["last_date"] == "2026-10-09"
    assert nvda["pnl_pct"] == pytest.approx(0.2)
    assert nvda["pct_to_stop"] == pytest.approx(0.6)
    assert nvda["stop_loss_price"] == 75.0
    assert nvda["status"] == "open"
    assert mu["last_close"] is None
    assert mu["pnl_pct"] is None
    assert mu["pct_to_stop"] is None
    assert alloc["cost_basis"] == pytest.approx(1200.0)
    assert alloc["market_value"] == pytest.approx(1400.0)  # MU valued at entry: 10*120 + 4*50
    assert alloc["pnl_pct"] == pytest.approx(1400.0 / 1200.0 - 1)


def test_positions_last_close_falls_back_to_adj_close(db):
    _seed_security(db, "NVDA")
    _seed_position(db, "ai_infra", "NVDA", 100.0, 10, 75.0)
    for date, close, adj in [("2026-10-08", 110.0, 110.0), ("2026-10-09", None, 130.0)]:
        connection.execute(
            "INSERT INTO prices (ticker, date, close, adj_close) VALUES ('NVDA',?,?,?)", (date, close, adj), db_path=db,
        )

    _, body = _get("/positions")

    [nvda] = body["allocations"][0]["positions"]
    assert nvda["last_close"] == 130.0
    assert nvda["last_date"] == "2026-10-09"
    assert nvda["pnl_pct"] == pytest.approx(0.3)


def test_positions_zero_stop_or_entry_price_does_not_crash(db):
    _seed_security(db, "NVDA")
    _seed_security(db, "MU")
    _seed_position(db, "ai_infra", "NVDA", 100.0, 10, 0.0, weight=0.6)
    _seed_position(db, "ai_infra", "MU", 0.0, 4, 40.0, weight=0.4)
    for ticker in ("NVDA", "MU"):
        connection.execute(
            "INSERT INTO prices (ticker, date, close, adj_close) VALUES (?,'2026-10-09',120.0,120.0)",
            (ticker,), db_path=db,
        )

    status, body = _get("/positions")

    assert status == 200
    nvda, mu = body["allocations"][0]["positions"]
    assert nvda["stop_loss_price"] == 0.0
    assert nvda["pct_to_stop"] is None
    assert nvda["pnl_pct"] == pytest.approx(0.2)
    assert mu["pnl_pct"] is None
    assert mu["pct_to_stop"] == pytest.approx(120.0 / 40.0 - 1)


def test_positions_include_rebalance_band(db):
    _seed_security(db, "NVDA")
    _seed_position(db, "ai_infra", "NVDA", 100.0, 10, 75.0)
    [position] = _get("/positions")[1]["allocations"][0]["positions"]
    assert position["rebalance_band_pct"] == pytest.approx(0.2)


def test_positions_group_by_allocation_in_name_order(db):
    for t in ("NVDA", "MU"):
        _seed_security(db, t)
    _seed_position(db, "growth", "NVDA", 100.0, 1, 75.0)
    _seed_position(db, "core", "MU", 50.0, 2, 40.0)
    _seed_position(db, "core", "NVDA", 100.0, 3, 75.0, weight=0.9)
    allocations = _get("/positions")[1]["allocations"]
    assert [a["name"] for a in allocations] == ["core", "growth"]
    assert [p["ticker"] for p in allocations[0]["positions"]] == ["NVDA", "MU"]
    assert allocations[0]["cost_basis"] == pytest.approx(400.0)
    assert allocations[1]["cost_basis"] == pytest.approx(100.0)
