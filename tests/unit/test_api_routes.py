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
