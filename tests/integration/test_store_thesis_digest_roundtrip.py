"""
Integration test — proves store_thesis (mcp_server/tools/write_tools.py,
Fix 2) and digest.build_digest_data (reports/digest.py) stay consistent
end-to-end, including when live signal data drifts out from under a
frozen screener_runs shortlist row after the thesis was stored.

Before Fix 2, store_thesis's _assemble_row-only path re-derived the
signal row live from securities/security_trend/financials/sector_ranks
at call time. If jobs/nightly.py refreshed security_trend for a ticker
after the screener last ran (a normal, expected occurrence — the
screener runs weekly, nightly ingestion runs nightly), a thesis stored
via store_thesis would hash against the drifted live row, and the
digest -- which always looks up thesis_text by hashing the FROZEN
screener_runs shortlist row -- would compute a different hash and show
_NO_THESIS_YET instead of the cached thesis text.

Fix 2 makes store_thesis look up the same frozen shortlist row
(_find_shortlist_row) the digest uses, so the hash always matches
regardless of what has happened to live signal data since.
"""
import json
from unittest.mock import patch

import config
from db import connection
from mcp_server.tools import write_tools
from reports import digest


def _seed_shortlist_row(db_path, ticker, as_of_date, rsi):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker, "Technology"), db_path=db_path,
    )
    stock = {
        "ticker": ticker, "sector": "Technology", "sector_rank": 2,
        "above_50ma": True, "above_200ma": True, "ma_alignment": True,
        "rsi": rsi, "macd_signal": "bullish", "rs_vs_sector": 1.05,
        "ev_ebitda_ttm": 45.2, "revenue_growth_ttm": 0.62, "composite_score": 0.8,
        "rank": 1,
    }
    connection.execute(
        "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) VALUES (?,?,?,?)",
        (as_of_date, "growth_momentum", json.dumps([stock]), f"{as_of_date}T12:00:00Z"),
        db_path=db_path,
    )
    return stock


def test_store_thesis_and_digest_stay_consistent_despite_live_signal_drift(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    ticker = "NVDA"
    as_of_date = "2026-09-01"
    _seed_shortlist_row(db_path, ticker, as_of_date, rsi=62.3)

    with patch.object(config, "DB_PATH", db_path):
        result = write_tools.store_thesis(ticker, "Momentum is strong and broad-based.", as_of_date)
        assert result["cached"] is False

        # Simulate drift: jobs/nightly.py refreshes security_trend for this
        # ticker the day after the screener ran, with a DIFFERENT rsi than
        # what's frozen in the screener_runs shortlist row.
        connection.execute(
            "INSERT INTO security_trend (date, ticker, above_50ma, above_200ma, "
            "ma_alignment, rsi, macd_signal, rs_vs_sector) VALUES (?,?,1,1,1,?,?,?)",
            ("2026-09-02", ticker, 71.9, "bearish", 0.88),
            db_path=db_path,
        )

        data = digest.build_digest_data(as_of_date)

    entry = next(s for s in data["shortlist"] if s["ticker"] == ticker)
    assert entry["thesis_text"] == "Momentum is strong and broad-based."


def test_store_thesis_and_digest_roundtrip_with_no_drift(tmp_path):
    """Basic sanity check: no intervening data changes, round trip works."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    ticker = "AAPL"
    as_of_date = "2026-09-01"
    _seed_shortlist_row(db_path, ticker, as_of_date, rsi=55.0)

    with patch.object(config, "DB_PATH", db_path):
        result = write_tools.store_thesis(ticker, "Steady uptrend with healthy fundamentals.", as_of_date)
        assert result["cached"] is False
        data = digest.build_digest_data(as_of_date)

    entry = next(s for s in data["shortlist"] if s["ticker"] == ticker)
    assert entry["thesis_text"] == "Steady uptrend with healthy fundamentals."
