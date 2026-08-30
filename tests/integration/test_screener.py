"""
Integration test for screener/screener.py against the real, shipped
growth_momentum.yaml profile (no mocked profile) — verifies the whole
pipeline end-to-end on a synthetic multi-ticker universe.
"""
from unittest.mock import patch

import config
from db import connection
from screener import screener

AS_OF = "2026-08-26"


def _seed_sector_rank(tmp_db, sector, rank):
    """sector_ranks is keyed by (date, sector), not per-ticker — every
    ticker in the same sector on the same date shares one rank. Seed it
    once per sector, separately from the tickers that reference it."""
    connection.execute(
        "INSERT OR REPLACE INTO sector_ranks (date, sector, rank) VALUES (?, ?, ?)",
        (AS_OF, sector, rank),
        db_path=tmp_db,
    )


def _seed(tmp_db, ticker, sector, above_50ma, above_200ma, rsi, rs_vs_sector,
          market_cap, revenue_growth):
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
    connection.execute(
        """INSERT INTO security_trend
           (date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector)
           VALUES (?, ?, ?, ?, ?, ?, 'bullish', ?)""",
        (AS_OF, ticker, above_50ma, above_200ma, above_50ma and above_200ma, rsi, rs_vs_sector),
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO financials (ticker, period, period_type, report_date, revenue_growth_ttm)
           VALUES (?, 'TTM', 'ttm', ?, ?)""",
        (ticker, AS_OF, revenue_growth),
        db_path=tmp_db,
    )


def test_growth_momentum_shortlist_respects_top_n_and_all_pass_filters(tmp_path, monkeypatch):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    monkeypatch.setattr(screener, "_EXCLUSIONS_DIR", tmp_path / "exclusions")

    with patch.object(config, "DB_PATH", str(db_path)):
        # Technology ranks 2 (passes sector_rank_max:5); Utilities ranks 9 (fails)
        _seed_sector_rank(str(db_path), "Technology", 2)
        _seed_sector_rank(str(db_path), "Utilities", 9)

        # 12 tickers pass every filter (more than top_n=10), all in Technology
        for i in range(1, 13):
            _seed(
                str(db_path), f"PASS{i:02d}", "Technology",
                above_50ma=True, above_200ma=True, rsi=50 + i % 10,
                rs_vs_sector=1.05 + i * 0.01, market_cap=5_000_000_000,
                revenue_growth=0.10,
            )
        # Tickers that each fail exactly one filter
        _seed(str(db_path), "FAIL_RSI_HIGH", "Technology", above_50ma=True,
              above_200ma=True, rsi=80, rs_vs_sector=1.1, market_cap=5_000_000_000,
              revenue_growth=0.10)
        _seed(str(db_path), "FAIL_SECTOR_RANK", "Utilities", above_50ma=True,
              above_200ma=True, rsi=55, rs_vs_sector=1.1, market_cap=5_000_000_000,
              revenue_growth=0.10)
        _seed(str(db_path), "FAIL_MARKET_CAP", "Technology", above_50ma=True,
              above_200ma=True, rsi=55, rs_vs_sector=1.1, market_cap=500_000_000,
              revenue_growth=0.10)

        shortlist = screener.run("growth_momentum", AS_OF)

        assert len(shortlist) <= 10
        tickers = {row["ticker"] for row in shortlist}
        assert "FAIL_RSI_HIGH" not in tickers
        assert "FAIL_SECTOR_RANK" not in tickers
        assert "FAIL_MARKET_CAP" not in tickers

        from screener import explainer
        profile = screener._load_profile("growth_momentum")
        for row in shortlist:
            result = explainer.explain(row["ticker"], row, profile)
            assert result["passed_all"] is True
