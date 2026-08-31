"""
Unit tests for screener/screener.py. Uses a small inline test profile
(not the shipped growth_momentum.yaml) so ranking/filtering logic tests
are decoupled from the real profile's thresholds — see
tests/integration/test_screener.py for the real-profile end-to-end test.

The composite-score numbers below were computed independently (plain
Python, not by re-deriving screener.py's own formula) before being
written into this file:
  AAA: sector_rank=2, rsi=55, rs_vs_sector=1.15, ma_alignment=True,  revenue_growth=0.12
    -> 0.30*(11-2)/10 + 0.25*1.15 + 0.20*(55-40)/30 + 0.15*1.0 + 0.10*0.12
    -> 0.30*0.9 + 0.25*1.15 + 0.20*0.5 + 0.15*1.0 + 0.10*0.12 = 0.8195
  BBB: sector_rank=4, rsi=65, rs_vs_sector=1.05, ma_alignment=False, revenue_growth=0.08
    -> 0.30*0.7 + 0.25*1.05 + 0.20*0.833333 + 0.15*0.0 + 0.10*0.08 = 0.647167
"""
from datetime import date, timedelta
from unittest.mock import patch

import pytest

import config
from db import connection
from screener import screener

_TEST_PROFILE = {
    "filters": {
        "above_50ma": True,
        "above_200ma": True,
        "rsi_min": 40,
        "rsi_max": 70,
        "rs_vs_sector_min": 1.0,
        "sector_rank_max": 5,
        "market_cap_min_B": 2,
        "revenue_growth_ttm_min": 0.05,
    },
    "ranking": {
        "weights": {
            "sector_rank_score": 0.30,
            "rs_vs_sector": 0.25,
            "rsi_score": 0.20,
            "ma_alignment": 0.15,
            "revenue_growth": 0.10,
        }
    },
    "output": {"top_n": 10},
    "invalidation": {"rsi_above": 75, "sector_rank_below": 7, "price_below_200ma": True},
}


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker, sector="Technology", market_cap=5_000_000_000):
    connection.execute(
        """INSERT INTO securities (ticker, name, sector, market_cap, security_type, active, created_at, updated_at)
           VALUES (?, ?, ?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker, sector, market_cap),
        db_path=tmp_db,
    )
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES (?, 'sp500', '2026-01-01')",
        (ticker,),
        db_path=tmp_db,
    )


def _seed_trend(tmp_db, ticker, as_of_date, above_50ma=True, above_200ma=True,
                 ma_alignment=True, rsi=55, rs_vs_sector=1.1, macd_signal="bullish"):
    connection.execute(
        """INSERT INTO security_trend
           (date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (as_of_date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector),
        db_path=tmp_db,
    )


def _seed_financials(tmp_db, ticker, revenue_growth_ttm=0.10):
    connection.execute(
        """INSERT INTO financials (ticker, period, period_type, report_date, revenue_growth_ttm)
           VALUES (?, 'TTM', 'ttm', ?, ?)""",
        (ticker, "2026-08-26", revenue_growth_ttm),
        db_path=tmp_db,
    )


def _seed_sector_rank(tmp_db, sector, as_of_date, rank):
    connection.execute(
        "INSERT INTO sector_ranks (date, sector, rank) VALUES (?, ?, ?)",
        (as_of_date, sector, rank),
        db_path=tmp_db,
    )


AS_OF = "2026-08-26"


def _seed_passing_ticker(tmp_db, ticker, sector_rank, rsi, rs_vs_sector, ma_alignment, revenue_growth,
                          sector="Technology"):
    # sector_ranks is keyed by (date, sector), not by ticker. Two tickers
    # seeded with different sector_rank values at the same as_of_date must
    # therefore live in different sectors, or the second seed's INSERT
    # collides with the first's on the (date, sector) primary key.
    _seed_security(tmp_db, ticker, sector=sector)
    _seed_trend(tmp_db, ticker, AS_OF, above_50ma=True, above_200ma=True,
                ma_alignment=ma_alignment, rsi=rsi, rs_vs_sector=rs_vs_sector)
    _seed_financials(tmp_db, ticker, revenue_growth_ttm=revenue_growth)
    _seed_sector_rank(tmp_db, sector, AS_OF, sector_rank)


def test_run_ranks_passing_candidates_by_composite_score(tmp_db, monkeypatch):
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", __import__("pathlib").Path(tmp_db).parent / "exclusions")

    _seed_passing_ticker(tmp_db, "AAA", sector_rank=2, rsi=55, rs_vs_sector=1.15,
                         ma_alignment=True, revenue_growth=0.12)
    _seed_passing_ticker(tmp_db, "BBB", sector_rank=4, rsi=65, rs_vs_sector=1.05,
                         ma_alignment=False, revenue_growth=0.08, sector="Financials")

    shortlist = screener.run("growth_momentum", AS_OF)

    assert [row["ticker"] for row in shortlist] == ["AAA", "BBB"]
    assert shortlist[0]["rank"] == 1
    assert shortlist[1]["rank"] == 2
    assert shortlist[0]["composite_score"] == pytest.approx(0.8195, abs=1e-4)
    assert shortlist[1]["composite_score"] == pytest.approx(0.647167, abs=1e-4)


def test_run_excludes_ticker_failing_above_200ma(tmp_db, monkeypatch):
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", __import__("pathlib").Path(tmp_db).parent / "exclusions")

    _seed_passing_ticker(tmp_db, "AAA", sector_rank=2, rsi=55, rs_vs_sector=1.15,
                         ma_alignment=True, revenue_growth=0.12)
    _seed_security(tmp_db, "CCC", sector="Financials")
    _seed_trend(tmp_db, "CCC", AS_OF, above_50ma=True, above_200ma=False,
                ma_alignment=False, rsi=55, rs_vs_sector=1.1)
    _seed_financials(tmp_db, "CCC", revenue_growth_ttm=0.10)
    _seed_sector_rank(tmp_db, "Financials", AS_OF, 3)

    shortlist = screener.run("growth_momentum", AS_OF)

    assert [row["ticker"] for row in shortlist] == ["AAA"]


def test_run_respects_top_n(tmp_db, monkeypatch):
    profile = {**_TEST_PROFILE, "output": {"top_n": 1}}
    monkeypatch.setattr(screener, "_load_profile", lambda name: profile)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", __import__("pathlib").Path(tmp_db).parent / "exclusions")

    _seed_passing_ticker(tmp_db, "AAA", sector_rank=2, rsi=55, rs_vs_sector=1.15,
                         ma_alignment=True, revenue_growth=0.12)
    _seed_passing_ticker(tmp_db, "BBB", sector_rank=4, rsi=65, rs_vs_sector=1.05,
                         ma_alignment=False, revenue_growth=0.08, sector="Financials")

    shortlist = screener.run("growth_momentum", AS_OF)

    assert len(shortlist) == 1
    assert shortlist[0]["ticker"] == "AAA"


def test_run_writes_exclusions_json(tmp_db, monkeypatch, tmp_path):
    exclusions_dir = tmp_path / "exclusions"
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", exclusions_dir)

    _seed_security(tmp_db, "CCC")
    _seed_trend(tmp_db, "CCC", AS_OF, above_50ma=True, above_200ma=False,
                ma_alignment=False, rsi=55, rs_vs_sector=1.1)
    _seed_financials(tmp_db, "CCC", revenue_growth_ttm=0.10)
    _seed_sector_rank(tmp_db, "Technology", AS_OF, 3)

    screener.run("growth_momentum", AS_OF)

    written = exclusions_dir / f"{AS_OF}-growth_momentum.json"
    assert written.exists()
    import json
    data = json.loads(written.read_text())
    assert any(entry["ticker"] == "CCC" for entry in data)


def test_run_writes_screener_run_row(tmp_db, monkeypatch):
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", __import__("pathlib").Path(tmp_db).parent / "exclusions")

    _seed_passing_ticker(tmp_db, "AAA", sector_rank=2, rsi=55, rs_vs_sector=1.15,
                         ma_alignment=True, revenue_growth=0.12)

    screener.run("growth_momentum", AS_OF)

    row = connection.fetchone(
        "SELECT run_date, profile, shortlist_json, computed_at FROM screener_runs "
        "WHERE run_date=? AND profile='growth_momentum'",
        (AS_OF,), db_path=tmp_db,
    )
    assert row is not None
    import json
    from datetime import datetime
    # Z-suffixed UTC ISO 8601, matching dev/api-spec.md's computed_at convention
    assert row["computed_at"].endswith("Z")
    datetime.fromisoformat(row["computed_at"].replace("Z", "+00:00"))

    shortlist = json.loads(row["shortlist_json"])
    assert [r["ticker"] for r in shortlist] == ["AAA"]
    # round-trip type fidelity — above_50ma/ma_alignment must survive the
    # JSON round-trip as real booleans, not the 0/1 ints SQLite returns
    # (screener.py's _candidate_rows() coerces these before this point)
    assert shortlist[0]["ma_alignment"] is True
    assert isinstance(shortlist[0]["sector_rank"], int)
    assert isinstance(shortlist[0]["composite_score"], float)


def test_run_writes_empty_shortlist_to_screener_run(tmp_db, monkeypatch):
    """Zero candidates passing all filters is a plausible weekly outcome —
    must still write a valid (empty-array) screener_runs row, not skip it."""
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", __import__("pathlib").Path(tmp_db).parent / "exclusions")

    _seed_security(tmp_db, "CCC")
    _seed_trend(tmp_db, "CCC", AS_OF, above_50ma=True, above_200ma=False,
                ma_alignment=False, rsi=55, rs_vs_sector=1.1)
    _seed_financials(tmp_db, "CCC", revenue_growth_ttm=0.10)
    _seed_sector_rank(tmp_db, "Technology", AS_OF, 3)

    screener.run("growth_momentum", AS_OF)

    row = connection.fetchone(
        "SELECT shortlist_json FROM screener_runs WHERE run_date=? AND profile='growth_momentum'",
        (AS_OF,), db_path=tmp_db,
    )
    assert row is not None
    import json
    assert json.loads(row["shortlist_json"]) == []


def test_run_replaces_prior_screener_run_row_on_rerun(tmp_db, monkeypatch):
    """(run_date, profile) is UNIQUE — rerunning for the same date/profile
    must replace the row, not accumulate a second one."""
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", __import__("pathlib").Path(tmp_db).parent / "exclusions")

    _seed_passing_ticker(tmp_db, "AAA", sector_rank=2, rsi=55, rs_vs_sector=1.15,
                         ma_alignment=True, revenue_growth=0.12)

    screener.run("growth_momentum", AS_OF)
    screener.run("growth_momentum", AS_OF)

    count = connection.fetchone(
        "SELECT COUNT(*) AS n FROM screener_runs WHERE run_date=? AND profile='growth_momentum'",
        (AS_OF,), db_path=tmp_db,
    )
    assert count["n"] == 1


def test_run_uses_latest_available_date_not_exact_match(tmp_db, monkeypatch):
    """security_trend/sector_ranks are dated the prior Friday; as_of_date is
    the following Monday — screener must still find the candidate."""
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", __import__("pathlib").Path(tmp_db).parent / "exclusions")

    friday = "2026-08-21"
    monday = "2026-08-24"
    _seed_security(tmp_db, "AAA")
    _seed_trend(tmp_db, "AAA", friday, above_50ma=True, above_200ma=True,
                ma_alignment=True, rsi=55, rs_vs_sector=1.15)
    _seed_financials(tmp_db, "AAA", revenue_growth_ttm=0.12)
    _seed_sector_rank(tmp_db, "Technology", friday, 2)

    shortlist = screener.run("growth_momentum", monday)

    assert [row["ticker"] for row in shortlist] == ["AAA"]


def test_get_invalidation_conditions_returns_profile_dict(monkeypatch):
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    result = screener.get_invalidation_conditions("growth_momentum")
    assert result == {"rsi_above": 75, "sector_rank_below": 7, "price_below_200ma": True}


def test_load_profile_rejects_path_traversal_in_profile_name():
    with pytest.raises(ValueError):
        screener._load_profile("../../../etc/passwd")


def test_run_rejects_invalid_as_of_date_format(tmp_db):
    with pytest.raises(ValueError):
        screener.run("growth_momentum", "not-a-date")


def test_write_exclusions_rejects_path_traversal_in_profile_name(tmp_path):
    with pytest.raises(ValueError):
        screener._write_exclusions("2026-08-26", "../../etc/passwd", [])


def test_exclusions_dir_defaults_under_repo_base_dir():
    assert screener._EXCLUSIONS_DIR == config.BASE_DIR / "reports" / "output" / "exclusions"


def test_run_logs_exclusion_for_ticker_missing_security_trend_row(tmp_db, monkeypatch):
    """A tagged, active ticker with no security_trend row must still show up
    in the exclusions log (with a real reason), not vanish silently."""
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    exclusions_dir = __import__("pathlib").Path(tmp_db).parent / "exclusions"
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", exclusions_dir)

    _seed_security(tmp_db, "NOTREND")
    _seed_financials(tmp_db, "NOTREND", revenue_growth_ttm=0.10)
    _seed_sector_rank(tmp_db, "Technology", AS_OF, 3)

    shortlist = screener.run("growth_momentum", AS_OF)

    assert "NOTREND" not in [row["ticker"] for row in shortlist]
    import json
    data = json.loads((exclusions_dir / f"{AS_OF}-growth_momentum.json").read_text())
    assert any(entry["ticker"] == "NOTREND" for entry in data)


def test_run_logs_exclusion_for_ticker_missing_financials_row(tmp_db, monkeypatch):
    """A tagged, active ticker with no financials row must still show up
    in the exclusions log (with a real reason), not vanish silently."""
    monkeypatch.setattr(screener, "_load_profile", lambda name: _TEST_PROFILE)
    exclusions_dir = __import__("pathlib").Path(tmp_db).parent / "exclusions"
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", exclusions_dir)

    _seed_security(tmp_db, "NOFIN")
    _seed_trend(tmp_db, "NOFIN", AS_OF, above_50ma=True, above_200ma=True,
                ma_alignment=True, rsi=55, rs_vs_sector=1.1)
    _seed_sector_rank(tmp_db, "Technology", AS_OF, 3)

    shortlist = screener.run("growth_momentum", AS_OF)

    assert "NOFIN" not in [row["ticker"] for row in shortlist]
    import json
    data = json.loads((exclusions_dir / f"{AS_OF}-growth_momentum.json").read_text())
    assert any(entry["ticker"] == "NOFIN" for entry in data)


def test_composite_score_raises_on_unknown_ranking_factor():
    profile = {**_TEST_PROFILE, "ranking": {"weights": {"not_a_real_factor": 1.0}}}
    row = {"ticker": "AAA"}
    with pytest.raises(ValueError):
        screener._composite_score(row, profile["ranking"]["weights"])
