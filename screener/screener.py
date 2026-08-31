"""
Applies a screener profile's filters to the security universe, ranks
passing candidates by composite score, and returns the top N. Delegates
all filter pass/fail logic to screener.explainer.explain() — this module
never re-implements filter comparison itself; the exclusion log is built
from the same explain() call that decides shortlist membership, so the
two can never disagree.
"""
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

import config
from db import connection
from screener import explainer

logger = logging.getLogger(__name__)

_PROFILES_DIR = Path(__file__).parent / "profiles"
_EXCLUSIONS_DIR = config.BASE_DIR / "reports" / "output" / "exclusions"

_PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_profile_name(profile_name: str) -> None:
    if not _PROFILE_NAME_RE.match(profile_name):
        raise ValueError(f"Invalid profile_name: {profile_name!r}")


def _validate_as_of_date(as_of_date: str) -> None:
    if not _DATE_RE.match(as_of_date):
        raise ValueError(f"Invalid as_of_date: {as_of_date!r}")

_RANKING_NORMALIZERS = {
    "sector_rank_score": lambda row: (11 - row["sector_rank"]) / 10 if row.get("sector_rank") is not None else None,
    "rs_vs_sector":      lambda row: row.get("rs_vs_sector"),
    "rsi_score":         lambda row: (row["rsi"] - 40) / 30 if row.get("rsi") is not None else None,
    "ma_alignment":      lambda row: 1.0 if row.get("ma_alignment") else 0.0,
    "revenue_growth":    lambda row: row.get("revenue_growth_ttm"),
}


def _load_profile(profile_name: str) -> dict:
    _validate_profile_name(profile_name)
    path = _PROFILES_DIR / f"{profile_name}.yaml"
    with open(path) as f:
        return yaml.safe_load(f)


_BOOL_COLUMNS = ("above_50ma", "above_200ma", "ma_alignment")


def _candidate_rows(universe: str, as_of_date: str) -> list[dict]:
    rows = connection.fetchall(
        """SELECT
               s.ticker, s.sector, s.market_cap, s.market_cap_band,
               st.above_50ma, st.above_200ma, st.ma_alignment, st.rsi,
               st.macd_signal, st.rs_vs_sector,
               f.revenue_growth_ttm, f.ev_ebitda_ttm,
               sr.rank AS sector_rank
           FROM securities s
           JOIN security_universe_tags t ON s.ticker = t.ticker AND t.tag = ?
           LEFT JOIN security_trend st ON st.ticker = s.ticker
                AND st.date = (SELECT MAX(date) FROM security_trend WHERE date <= ?)
           LEFT JOIN financials f ON f.ticker = s.ticker AND f.period_type = 'ttm'
           LEFT JOIN sector_ranks sr ON sr.sector = s.sector
                AND sr.date = (SELECT MAX(date) FROM sector_ranks WHERE date <= ?)
           WHERE s.active = 1 AND s.security_type = 'equity'""",
        (universe, as_of_date, as_of_date),
    )
    candidates = []
    for r in rows:
        row = dict(r)
        # sqlite3 has no native BOOLEAN type — above_50ma/above_200ma/ma_alignment
        # are stored as INTEGER (0/1) and come back as Python int, not bool.
        # explainer.evaluate_filter() checks bool filters with `is True`, which
        # is False for the int 1 — coerce here so real DB rows behave the same
        # as the Python-bool values explainer's own unit tests use.
        for col in _BOOL_COLUMNS:
            if row.get(col) is not None:
                row[col] = bool(row[col])
        candidates.append(row)
    return candidates


def _composite_score(row: dict, weights: dict) -> float:
    score = 0.0
    for factor_name, weight in weights.items():
        if factor_name not in _RANKING_NORMALIZERS:
            raise ValueError(f"Unknown ranking factor {factor_name!r} in profile")
        value = _RANKING_NORMALIZERS[factor_name](row)
        if value is None:
            continue
        score += weight * value
    return round(score, 6)


def run(profile_name: str, as_of_date: str, universe: str = "sp500") -> list[dict]:
    """
    Load profile_name, build the candidate universe as of as_of_date
    (latest security_trend/sector_ranks rows on or before that date),
    filter via explainer.explain(), rank passing rows by composite score,
    and return the top_n. Writes excluded tickers + reasons to
    reports/output/exclusions/{as_of_date}-{profile_name}.json, and
    materializes the shortlist itself into screener_runs (arch-design.md
    §4 step 4 — read by the future MCP get_screener_output tool).

    KNOWN LIMITATION: unlike security_trend/sector_ranks, the financials
    join is not date-scoped to as_of_date — the financials table only ever
    retains the single latest TTM row per ticker (see
    data/financial_ingestion.py's _upsert_ttm, an INSERT OR REPLACE with no
    history), so there is no point-in-time TTM data to join against. Calls
    with as_of_date != today will use today's TTM financials regardless of
    as_of_date, a look-ahead bias for any historical/backtest use of this
    function. Fixing this requires retaining historical TTM snapshots, out
    of scope here.
    """
    _validate_profile_name(profile_name)
    _validate_as_of_date(as_of_date)
    profile = _load_profile(profile_name)
    candidates = _candidate_rows(universe, as_of_date)

    passing = []
    exclusions = []
    for row in candidates:
        result = explainer.explain(row["ticker"], row, profile)
        if result["passed_all"]:
            passing.append(row)
        else:
            reasons = {
                name: f["label"] for name, f in result["filters"].items() if not f["passed"]
            }
            exclusions.append({"ticker": row["ticker"], "reasons": reasons})

    weights = profile["ranking"]["weights"]
    for row in passing:
        row["composite_score"] = _composite_score(row, weights)

    passing.sort(key=lambda r: r["composite_score"], reverse=True)
    top_n = profile["output"]["top_n"]
    shortlist = passing[:top_n]
    for i, row in enumerate(shortlist):
        row["rank"] = i + 1

    _write_exclusions(as_of_date, profile_name, exclusions)
    _write_screener_run(as_of_date, profile_name, shortlist)

    return shortlist


def get_invalidation_conditions(profile_name: str) -> dict:
    """Load profile_name and return its invalidation dict verbatim."""
    profile = _load_profile(profile_name)
    return profile["invalidation"]


def _write_exclusions(as_of_date: str, profile_name: str, exclusions: list[dict]) -> None:
    _validate_as_of_date(as_of_date)
    _validate_profile_name(profile_name)
    _EXCLUSIONS_DIR.mkdir(parents=True, exist_ok=True)
    path = _EXCLUSIONS_DIR / f"{as_of_date}-{profile_name}.json"
    with open(path, "w") as f:
        json.dump(exclusions, f, indent=2)


def _write_screener_run(as_of_date: str, profile_name: str, shortlist: list[dict]) -> None:
    """Materialize the shortlist into screener_runs, keyed by (run_date,
    profile) — a rerun for the same date/profile replaces the prior row
    rather than accumulating duplicates (matches sector_ranks/macro_signals'
    existing INSERT OR REPLACE upsert pattern)."""
    _validate_as_of_date(as_of_date)
    _validate_profile_name(profile_name)
    # dev/api-spec.md's computed_at convention is Z-suffixed (e.g.
    # "2026-06-22T07:08:44Z"), not Python's default "+00:00" offset —
    # match it so a future MCP get_screener_output handler doesn't need
    # to normalize two different UTC timestamp formats.
    computed_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    connection.execute(
        """INSERT OR REPLACE INTO screener_runs (run_date, profile, shortlist_json, computed_at)
           VALUES (?, ?, ?, ?)""",
        (as_of_date, profile_name, json.dumps(shortlist), computed_at),
    )
