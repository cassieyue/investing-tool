# Investor Profile v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the single-row, self-picked-label `investor_profile` system with a versioned, dual-scored (tolerance × capacity) risk assessment, multi-goal tracking with required-risk reconciliation, multi-account support, and staleness review triggers.

**Architecture:** Three new append-only SQLite tables (`investor_profile_versions`, `investor_goal_versions`, `goal_funding_checks`) replace the single mutable `investor_profile` table. A new `portfolio/risk_questionnaire.py` holds frozen question wording and pure scoring functions. `portfolio/investor_profile.py` and a new `portfolio/investor_goals.py` handle versioned persistence. `portfolio/allocation_rules.py`'s public interface changes to a continuous score-driven curve. `portfolio/recommend.py` changes to work per-goal. `jobs/health_check.py` gains three staleness checks, looped across every managed account.

**Tech Stack:** Python 3.14, SQLite (via `db/connection.py`), `pytest`. No new dependencies.

**Spec:** `pm/prd.md`'s "PRD Addendum — Investor Profile v2" (2026-08-31, updated 2026-09-01) and `dev/arch-design.md` §18 (ADR-35 through ADR-41). Read both before starting — this plan implements their decisions verbatim and does not re-derive them.

## Global Constraints

- No new external dependencies — `numpy`/`scipy` (already installed) and the standard library only.
- `investor_profile_versions` and `investor_goal_versions` are insert-only — no `UPDATE` or `DELETE` statements against either table, anywhere, ever (ADR-36).
- No access-control/authentication code of any kind — every account is equally readable/writable by the same single operator (ADR-41). Do not add permission checks, user IDs, or auth of any kind.
- All question wording in `portfolio/risk_questionnaire.py` must match `pm/prd.md` §10's "Frozen question bank" verbatim — do not paraphrase or reword (ADR-37).
- Every new DB write goes through `db/connection.py`'s `execute()`/`fetchone()`/`fetchall()` — no direct `sqlite3` calls elsewhere, matching existing codebase convention.
- Follow the existing test convention: a `tmp_db` pytest fixture (`connection.init_schema(db_path=...)` + `patch.object(config, "DB_PATH", ...)`) for every DB-touching test — copy the fixture from `tests/unit/test_investor_profile.py`, don't reinvent it.

---

## Task 1: Schema — three new tables, drop the old `investor_profile` declaration

**Files:**
- Modify: `db/schema.sql` (add 3 tables + 3 indices near the existing `investor_profile`/`alerts` block around line 274; remove the `investor_profile` `CREATE TABLE` block)
- Test: `tests/unit/test_schema_investor_profile_v2.py` (new)

**Interfaces:**
- Produces (for later tasks): the following tables and columns, exactly as named here — later tasks must use these exact names.

```sql
CREATE TABLE IF NOT EXISTS investor_profile_versions (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    name                 TEXT NOT NULL,
    tolerance_score      REAL NOT NULL,
    capacity_score       REAL NOT NULL,
    effective_risk_score REAL NOT NULL,
    bound_by             TEXT NOT NULL,          -- 'tolerance' or 'capacity'
    experience_level     TEXT,                    -- informational only, not scored
    answers_json         TEXT NOT NULL,           -- raw Q->A capture, all questions incl. investment_objective
    market_context       REAL,                    -- trailing 13-week SPY return (decimal fraction) at scoring time
    created_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS investor_goal_versions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_name       TEXT NOT NULL,
    goal_name          TEXT NOT NULL,
    target_amount      REAL NOT NULL,
    target_date        TEXT NOT NULL,             -- ISO date; horizon_years is always derived, never stored
    capital_allocated  REAL NOT NULL,
    status             TEXT NOT NULL DEFAULT 'active',  -- active / achieved / abandoned
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS goal_funding_checks (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_name             TEXT NOT NULL,
    goal_name                TEXT NOT NULL,
    profile_version_id       INTEGER NOT NULL REFERENCES investor_profile_versions(id),
    goal_version_id          INTEGER NOT NULL REFERENCES investor_goal_versions(id),
    as_of_date               TEXT NOT NULL,
    implied_required_return  REAL NOT NULL,
    supported_return         REAL,
    is_underfunded           INTEGER NOT NULL,     -- 0/1
    warning                  TEXT,
    created_at               TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_investor_profile_versions_name_date
    ON investor_profile_versions(name, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_investor_goal_versions_name_date
    ON investor_goal_versions(profile_name, goal_name, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_goal_funding_checks_name_date
    ON goal_funding_checks(profile_name, goal_name, created_at DESC);
```

- [ ] **Step 1: Write the failing test**

Create `tests/unit/test_schema_investor_profile_v2.py`:

```python
"""
Verifies the three Investor Profile v2 tables and their indices exist
after init_schema(), and that the old investor_profile table is gone.
"""
from db import connection


def test_new_tables_exist_after_init_schema(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    tables = {
        r["name"] for r in connection.fetchall(
            "SELECT name FROM sqlite_master WHERE type='table'", db_path=db_path
        )
    }
    assert "investor_profile_versions" in tables
    assert "investor_goal_versions" in tables
    assert "goal_funding_checks" in tables
    assert "investor_profile" not in tables


def test_investor_profile_versions_columns(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    cols = {r["name"] for r in connection.fetchall(
        "PRAGMA table_info(investor_profile_versions)", db_path=db_path
    )}
    assert cols == {
        "id", "name", "tolerance_score", "capacity_score", "effective_risk_score",
        "bound_by", "experience_level", "answers_json", "market_context", "created_at",
    }


def test_investor_goal_versions_columns(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    cols = {r["name"] for r in connection.fetchall(
        "PRAGMA table_info(investor_goal_versions)", db_path=db_path
    )}
    assert cols == {
        "id", "profile_name", "goal_name", "target_amount", "target_date",
        "capital_allocated", "status", "created_at",
    }


def test_goal_funding_checks_columns(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)

    cols = {r["name"] for r in connection.fetchall(
        "PRAGMA table_info(goal_funding_checks)", db_path=db_path
    )}
    assert cols == {
        "id", "profile_name", "goal_name", "profile_version_id", "goal_version_id",
        "as_of_date", "implied_required_return", "supported_return",
        "is_underfunded", "warning", "created_at",
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/unit/test_schema_investor_profile_v2.py -v`
Expected: FAIL — `investor_profile_versions` etc. don't exist yet (assertion errors on the `tables`/`cols` sets).

- [ ] **Step 3: Edit `db/schema.sql`**

Find the existing block (around line 274):
```sql
CREATE TABLE IF NOT EXISTS investor_profile (
    name              TEXT PRIMARY KEY,   -- 'default' for a single-user setup; named profiles supported for free
    capital           REAL NOT NULL,
    risk_tolerance    TEXT NOT NULL,       -- conservative / moderate / aggressive
    horizon_years     INTEGER NOT NULL,
    updated_at        TEXT NOT NULL
);
```

Replace it with the three `CREATE TABLE` statements shown in this task's Interfaces section above (do not keep the old `investor_profile` table declaration).

Then, in the indices block at the end of `db/schema.sql` (after `idx_news_headlines_unclassified`), append the three `CREATE INDEX` statements shown above.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m pytest tests/unit/test_schema_investor_profile_v2.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Run the full test suite to check for collateral damage**

Run: `python3 -m pytest -q`
Expected: `tests/unit/test_investor_profile.py` and `tests/unit/test_allocation_rules.py` and `tests/unit/test_recommend.py` will now FAIL — this is expected, they test the old interface and are replaced in Tasks 3, 5, 7. Confirm no *other* test file fails (if something outside those three fails, stop and investigate before continuing).

- [ ] **Step 6: Commit**

```bash
git add db/schema.sql tests/unit/test_schema_investor_profile_v2.py
git commit -m "feat: add Investor Profile v2 schema (versioned profile/goal/funding-check tables)"
```

---

## Task 2: `portfolio/risk_questionnaire.py` — frozen questions and pure scoring functions

**Files:**
- Create: `portfolio/risk_questionnaire.py`
- Test: `tests/unit/test_risk_questionnaire.py`

**Interfaces:**
- Produces (for Task 3): `score_tolerance(answers: dict) -> dict` returning `{"score": float, "consistency_divergence": bool}`; `score_capacity(answers: dict) -> float`; `combine_scores(tolerance_score: float, capacity_score: float, prior_effective_score: float | None) -> dict` returning `{"raw_effective": float, "effective_risk_score": float, "bound_by": str}`; the `TOLERANCE_QUESTIONS` and `CAPACITY_BANDS` constants themselves (for any future interactive-delivery code to read verbatim).

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_risk_questionnaire.py`:

```python
"""
Unit tests for portfolio/risk_questionnaire.py. Pure functions, no DB.
"""
import pytest


def test_score_tolerance_all_lowest_answers_scores_minimum_possible():
    from portfolio import risk_questionnaire as rq
    answers = {"q1": "A", "q2": "A", "q3": "A", "q4": "A"}
    result = rq.score_tolerance(answers)
    assert result["score"] == pytest.approx(20.0)  # (1+1+1+1)/20 * 100 -- 20.0 is the floor, not 0, since every question's minimum is 1pt not 0
    assert result["consistency_divergence"] is False


def test_score_tolerance_all_highest_answers_scores_near_max():
    from portfolio import risk_questionnaire as rq
    answers = {"q1": "C", "q2": "D", "q3": "C", "q4": "C"}
    result = rq.score_tolerance(answers)
    assert result["score"] == pytest.approx(100.0)  # (5+5+5+5)/20 * 100


def test_score_tolerance_uses_fallback_when_q1_is_d():
    from portfolio import risk_questionnaire as rq
    answers = {"q1": "D", "q1_fallback": "C", "q2": "A", "q3": "A", "q4": "A"}
    result = rq.score_tolerance(answers)
    # q1 contributes 5 (fallback C), q2=1, q3=1, q4=1 -> (5+1+1+1)/20*100 = 40
    assert result["score"] == pytest.approx(40.0)


def test_score_tolerance_raises_if_q1_is_d_without_fallback():
    from portfolio import risk_questionnaire as rq
    with pytest.raises(ValueError, match="q1_fallback"):
        rq.score_tolerance({"q1": "D", "q2": "A", "q3": "A", "q4": "A"})


def test_score_tolerance_flags_large_q3_q4_divergence():
    from portfolio import risk_questionnaire as rq
    # q3=A (1pt, low category) vs q4=C (5pt, high category) -> 2 categories apart -> flagged
    answers = {"q1": "A", "q2": "A", "q3": "A", "q4": "C"}
    result = rq.score_tolerance(answers)
    assert result["consistency_divergence"] is True


def test_score_tolerance_does_not_flag_adjacent_q3_q4_categories():
    from portfolio import risk_questionnaire as rq
    # q3=A (1pt) vs q4=B (3pt) -> 1 category apart -> not flagged
    answers = {"q1": "A", "q2": "A", "q3": "A", "q4": "B"}
    result = rq.score_tolerance(answers)
    assert result["consistency_divergence"] is False


def test_score_tolerance_rejects_unknown_option_letter():
    from portfolio import risk_questionnaire as rq
    with pytest.raises(ValueError, match="q2"):
        rq.score_tolerance({"q1": "A", "q2": "Z", "q3": "A", "q4": "A"})


def test_score_capacity_all_best_answers_scores_100():
    from portfolio import risk_questionnaire as rq
    answers = {
        "income_stability": "stable", "emergency_fund_months": "6+",
        "dependents": "0", "debt_to_income": "<15%",
    }
    assert rq.score_capacity(answers) == pytest.approx(100.0)


def test_score_capacity_all_worst_answers_scores_low():
    from portfolio import risk_questionnaire as rq
    answers = {
        "income_stability": "unstable", "emergency_fund_months": "<1",
        "dependents": "3+", "debt_to_income": ">50%",
    }
    # (20 + 10 + 40 + 10) / 4 = 20.0
    assert rq.score_capacity(answers) == pytest.approx(20.0)


def test_score_capacity_rejects_unknown_band():
    from portfolio import risk_questionnaire as rq
    with pytest.raises(ValueError, match="income_stability"):
        rq.score_capacity({
            "income_stability": "sometimes", "emergency_fund_months": "6+",
            "dependents": "0", "debt_to_income": "<15%",
        })


def test_combine_scores_uses_min_and_reports_bound_by_capacity():
    from portfolio import risk_questionnaire as rq
    result = rq.combine_scores(tolerance_score=80.0, capacity_score=40.0, prior_effective_score=None)
    assert result["raw_effective"] == pytest.approx(40.0)
    assert result["bound_by"] == "capacity"
    assert result["effective_risk_score"] == pytest.approx(40.0)  # no prior -> unsmoothed


def test_combine_scores_bound_by_tolerance_on_tie_or_lower_tolerance():
    from portfolio import risk_questionnaire as rq
    result = rq.combine_scores(tolerance_score=40.0, capacity_score=80.0, prior_effective_score=None)
    assert result["bound_by"] == "tolerance"


def test_combine_scores_smooths_against_prior():
    from portfolio import risk_questionnaire as rq
    result = rq.combine_scores(tolerance_score=80.0, capacity_score=80.0, prior_effective_score=20.0)
    # raw_effective=80, smoothed = 0.6*80 + 0.4*20 = 56.0
    assert result["raw_effective"] == pytest.approx(80.0)
    assert result["effective_risk_score"] == pytest.approx(56.0)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_risk_questionnaire.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'portfolio.risk_questionnaire'`

- [ ] **Step 3: Write the implementation**

Create `portfolio/risk_questionnaire.py`:

```python
"""
Frozen, verbatim risk-tolerance and risk-capacity questionnaire, plus their
scoring functions. Per ADR-37 (dev/arch-design.md), the exact wording below
must be presented as-is in every session — never paraphrased — so a score
from one version and the next are measuring the same instrument.

Tolerance is psychological (4 scored items); capacity is financial
(4 deterministic-band items). Both score 0-100. Combined via min() —
"the more conservative wins" — per ADR-35, then smoothed against the
profile's prior version to dampen documented market-condition-driven
noise in self-reported risk tolerance.
"""

TOLERANCE_QUESTIONS = {
    "q1": {
        "prompt": (
            "Think back to a real market downturn you experienced as an investor "
            "— for example the COVID crash in March 2020 or the 2022 decline. "
            "What did you actually do with your investments at the time?"
        ),
        "options": {
            "A": ("Sold some or all to limit further loss", 1),
            "B": ("Held steady, changed nothing", 3),
            "C": ("Invested more while prices were down", 5),
            "D": ("I wasn't investing yet", None),  # routes to q1_fallback
        },
    },
    "q1_fallback": {
        "prompt": (
            "If you had to choose: (A) a smaller, steady return you can count on, "
            "or (B) willing to risk down years for a chance at meaningfully higher "
            "long-run returns?"
        ),
        "options": {
            "A": ("Smaller, steady, count-on-it", 1),
            "B": ("In between, some of both", 3),
            "C": ("Willing to risk down years for higher long-run returns", 5),
        },
    },
    "q2": {
        "prompt": "Imagine $20,000 to invest for 10 years. Which best/worst-case range would you choose?",
        "options": {
            "A": ("+$1,000 best / $0 worst", 1),
            "B": ("+$4,000 best / -$1,000 worst", 2),
            "C": ("+$13,000 best / -$4,000 worst", 4),
            "D": ("+$24,000 best / -$12,000 worst", 5),
        },
    },
    "q3": {
        "prompt": (
            "How comfortable are you seeing your portfolio lose value for a year "
            "or more, if you believe it will likely recover?"
        ),
        "options": {
            "A": ("Very uncomfortable, I'd move to safety", 1),
            "B": ("Somewhat uncomfortable, but I'd stay the course", 3),
            "C": ("Comfortable, I understand this is part of long-term investing", 5),
        },
    },
    "q4": {
        "prompt": (
            "If your portfolio were down 15% a year from now, but you had many "
            "years until you needed the money, how would you feel about "
            "continuing to hold it?"
        ),
        "options": {
            "A": ("Very anxious, likely want out", 1),
            "B": ("A bit uneasy, but likely stay in", 3),
            "C": ("Fine with it", 5),
        },
    },
}

# Informational only — asked, but never scored into tolerance (ADR-37: folding
# self-reported experience into a risk score rewards overconfidence, not
# genuinely higher tolerance).
EXPERIENCE_LEVELS = ("novice", "some", "experienced")
INVESTMENT_OBJECTIVES = ("growth", "income", "preservation")

CAPACITY_BANDS = {
    "income_stability": {"stable": 100, "variable": 60, "unstable": 20},
    "emergency_fund_months": {"6+": 100, "3-6": 70, "1-3": 40, "<1": 10},
    "dependents": {"0": 100, "1-2": 70, "3+": 40},
    "debt_to_income": {"<15%": 100, "15-35%": 70, "35-50%": 40, ">50%": 10},
}

_SCORED_TOLERANCE_QUESTIONS = ("q1", "q2", "q3", "q4")
_MAX_POINTS_PER_QUESTION = 5
_CATEGORY_INDEX = {1: 0, 2: 0, 3: 1, 4: 1, 5: 2}  # collapse point values to 3 divergence categories


def score_tolerance(answers: dict) -> dict:
    """
    answers: {"q1": "A", "q2": "D", "q3": "C", "q4": "C", ...}. If q1 is "D"
    (wasn't investing yet), "q1_fallback" must also be provided.
    Returns {"score": 0-100 float, "consistency_divergence": bool} — True if
    q3 and q4 (the same underlying construct, reworded) differ by more than
    one category; the caller decides what to do with that flag, this
    function only detects it.
    """
    points = {}
    for q in _SCORED_TOLERANCE_QUESTIONS:
        if q not in answers:
            raise ValueError(f"Missing answer for {q!r}")
        letter = answers[q]
        options = TOLERANCE_QUESTIONS[q]["options"]
        if letter not in options:
            raise ValueError(f"Unknown option {letter!r} for {q!r}")
        pts = options[letter][1]
        if pts is None:  # q1 == "D" -> use fallback
            if "q1_fallback" not in answers:
                raise ValueError("q1 was 'D' but no 'q1_fallback' answer was given")
            fb_letter = answers["q1_fallback"]
            fb_options = TOLERANCE_QUESTIONS["q1_fallback"]["options"]
            if fb_letter not in fb_options:
                raise ValueError(f"Unknown option {fb_letter!r} for 'q1_fallback'")
            pts = fb_options[fb_letter][1]
        points[q] = pts

    total = sum(points.values())
    max_total = _MAX_POINTS_PER_QUESTION * len(_SCORED_TOLERANCE_QUESTIONS)
    score = (total / max_total) * 100

    q3_cat = _CATEGORY_INDEX[points["q3"]]
    q4_cat = _CATEGORY_INDEX[points["q4"]]
    divergence = abs(q3_cat - q4_cat) >= 2

    return {"score": score, "consistency_divergence": divergence}


def score_capacity(answers: dict) -> float:
    """answers: {"income_stability": "stable", "emergency_fund_months": "6+",
    "dependents": "0", "debt_to_income": "<15%"}. Returns 0-100 average of
    the four deterministic band values."""
    values = []
    for factor, bands in CAPACITY_BANDS.items():
        if factor not in answers:
            raise ValueError(f"Missing answer for {factor!r}")
        band = answers[factor]
        if band not in bands:
            raise ValueError(f"Unknown band {band!r} for {factor!r}")
        values.append(bands[band])
    return sum(values) / len(values)


def combine_scores(tolerance_score: float, capacity_score: float, prior_effective_score: float | None) -> dict:
    """min(tolerance, capacity) -> raw_effective, smoothed 60/40 against
    prior_effective_score if one exists (ADR-35). Returns
    {"raw_effective": float, "effective_risk_score": float, "bound_by": str}."""
    raw_effective = min(tolerance_score, capacity_score)
    bound_by = "tolerance" if tolerance_score <= capacity_score else "capacity"
    if prior_effective_score is None:
        effective = raw_effective
    else:
        effective = 0.6 * raw_effective + 0.4 * prior_effective_score
    return {"raw_effective": raw_effective, "effective_risk_score": effective, "bound_by": bound_by}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_risk_questionnaire.py -v`
Expected: PASS (13 tests)

- [ ] **Step 5: Commit**

```bash
git add portfolio/risk_questionnaire.py tests/unit/test_risk_questionnaire.py
git commit -m "feat: add portfolio/risk_questionnaire.py — frozen questions, tolerance/capacity scoring"
```

---

## Task 3: `portfolio/investor_profile.py` — versioned persistence

**Files:**
- Modify: `portfolio/investor_profile.py` (full rewrite)
- Modify: `tests/unit/test_investor_profile.py` (full rewrite — old tests target the removed `save_profile`/`get_profile` interface)

**Interfaces:**
- Consumes: `risk_questionnaire.score_tolerance(answers) -> dict`, `.score_capacity(answers) -> dict`, `.combine_scores(tolerance_score, capacity_score, prior_effective_score) -> dict` (Task 2)
- Produces (for Tasks 6, 7, 9): `save_profile_version(name, tolerance_answers, capacity_answers, experience_level, investment_objective, as_of_date=None) -> dict` (returns the full saved row as a dict, including its `id`); `get_latest_profile_version(name="default") -> dict | None`; `get_profile_history(name="default") -> list[dict]` (oldest to newest); `list_profile_names() -> list[str]` (all distinct account names that have at least one version, for Task 9's multi-account rollup)

- [ ] **Step 1: Write the failing tests**

Replace the full contents of `tests/unit/test_investor_profile.py`:

```python
"""
Unit tests for portfolio/investor_profile.py (Investor Profile v2 —
versioned, dual-scored). Replaces the old single-row save_profile()/
get_profile() interface entirely.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


_TOLERANCE_ANSWERS = {"q1": "B", "q2": "C", "q3": "B", "q4": "B"}
_CAPACITY_ANSWERS = {
    "income_stability": "stable", "emergency_fund_months": "6+",
    "dependents": "1-2", "debt_to_income": "15-35%",
}


def test_save_profile_version_persists_and_returns_scores(tmp_db):
    from portfolio import investor_profile

    result = investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS,
        experience_level="some", investment_objective="growth",
        as_of_date="2026-09-01",
    )

    assert result["name"] == "default"
    assert result["tolerance_score"] == pytest.approx(65.0)  # (3+4+3+3)/20*100
    assert result["capacity_score"] == pytest.approx(85.0)   # (100+100+70+70)/4
    assert result["bound_by"] == "tolerance"
    assert result["effective_risk_score"] == pytest.approx(65.0)  # min(65,85)=65, no prior version -> unsmoothed
    assert result["experience_level"] == "some"
    assert "id" in result


def test_get_latest_profile_version_returns_none_when_nothing_saved(tmp_db):
    from portfolio import investor_profile
    assert investor_profile.get_latest_profile_version() is None
    assert investor_profile.get_latest_profile_version("some_other_name") is None


def test_get_latest_profile_version_returns_the_most_recent(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-01-01",
    )
    second = investor_profile.save_profile_version(
        "default", {"q1": "A", "q2": "A", "q3": "A", "q4": "A"}, _CAPACITY_ANSWERS,
        "some", "growth", as_of_date="2026-06-01",
    )

    latest = investor_profile.get_latest_profile_version()
    assert latest["id"] == second["id"]


def test_save_profile_version_smooths_against_prior(tmp_db):
    from portfolio import investor_profile

    # first version: tolerance 100, capacity 100 -> raw_effective 100, no prior -> 100
    investor_profile.save_profile_version(
        "default", {"q1": "C", "q2": "D", "q3": "C", "q4": "C"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "experienced", "growth", as_of_date="2026-01-01",
    )
    # second version: tolerance (1+1+1+1)/20*100=20.0, capacity (20+10+40+10)/4=20.0
    # -> raw_effective = min(20,20) = 20.0, smoothed = 0.6*20 + 0.4*100 = 52.0
    second = investor_profile.save_profile_version(
        "default", {"q1": "A", "q2": "A", "q3": "A", "q4": "A"},
        {"income_stability": "unstable", "emergency_fund_months": "<1", "dependents": "3+", "debt_to_income": ">50%"},
        "novice", "preservation", as_of_date="2026-06-01",
    )

    assert second["raw_effective"] == pytest.approx(20.0)
    assert second["effective_risk_score"] == pytest.approx(52.0)


def test_save_profile_version_is_insert_only_not_overwrite(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-01-01",
    )
    investor_profile.save_profile_version(
        "default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-06-01",
    )

    history = investor_profile.get_profile_history()
    assert len(history) == 2


def test_save_profile_version_supports_multiple_accounts_independently(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "cassia-default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", {"q1": "A", "q2": "A", "q3": "A", "q4": "A"}, _CAPACITY_ANSWERS,
        "novice", "preservation", as_of_date="2026-09-01",
    )

    cassia = investor_profile.get_latest_profile_version("cassia-default")
    jean = investor_profile.get_latest_profile_version("parents-jean")
    assert cassia["tolerance_score"] == pytest.approx(65.0)   # (3+4+3+3)/20*100
    assert jean["tolerance_score"] == pytest.approx(20.0)     # (1+1+1+1)/20*100


def test_list_profile_names_returns_all_distinct_accounts(tmp_db):
    from portfolio import investor_profile

    investor_profile.save_profile_version(
        "cassia-default", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", _TOLERANCE_ANSWERS, _CAPACITY_ANSWERS, "some", "growth", as_of_date="2026-09-02",
    )

    names = investor_profile.list_profile_names()
    assert sorted(names) == ["cassia-default", "parents-jean"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_investor_profile.py -v`
Expected: FAIL — `AttributeError: module 'portfolio.investor_profile' has no attribute 'save_profile_version'`

- [ ] **Step 3: Write the implementation**

Replace the full contents of `portfolio/investor_profile.py`:

```python
"""
Versioned investor risk profile — every re-scoring inserts a new row into
investor_profile_versions, never overwrites (ADR-36). Combines
risk_questionnaire's tolerance/capacity scoring with cross-version
smoothing (ADR-35). Multiple independent accounts are supported for free
via the `name` parameter (ADR-41) — e.g. "cassia-default", "parents-jean" —
with no access-control layer, since there is only ever one operator.
"""
import json
from datetime import date

from db import connection
from portfolio import risk_questionnaire


def save_profile_version(
    name: str,
    tolerance_answers: dict,
    capacity_answers: dict,
    experience_level: str,
    investment_objective: str,
    as_of_date: str = None,
) -> dict:
    """
    Score tolerance_answers/capacity_answers, combine + smooth against
    name's prior version (if any), and insert a new investor_profile_versions
    row. Raises ValueError (via risk_questionnaire) for malformed answers,
    before any write. Returns the full saved row as a dict, including its id.
    """
    if experience_level not in risk_questionnaire.EXPERIENCE_LEVELS:
        raise ValueError(
            f"Invalid experience_level {experience_level!r} — must be one of "
            f"{risk_questionnaire.EXPERIENCE_LEVELS}"
        )
    if investment_objective not in risk_questionnaire.INVESTMENT_OBJECTIVES:
        raise ValueError(
            f"Invalid investment_objective {investment_objective!r} — must be one of "
            f"{risk_questionnaire.INVESTMENT_OBJECTIVES}"
        )

    tolerance_result = risk_questionnaire.score_tolerance(tolerance_answers)
    capacity_score = risk_questionnaire.score_capacity(capacity_answers)

    prior = get_latest_profile_version(name)
    prior_effective = prior["effective_risk_score"] if prior else None

    combined = risk_questionnaire.combine_scores(
        tolerance_result["score"], capacity_score, prior_effective,
    )

    today = as_of_date or date.today().isoformat()
    market_context = _trailing_spy_return(today)
    answers_json = json.dumps({
        "tolerance_answers": tolerance_answers,
        "capacity_answers": capacity_answers,
        "investment_objective": investment_objective,
        "consistency_divergence": tolerance_result["consistency_divergence"],
    })

    cursor = connection.execute(
        """INSERT INTO investor_profile_versions
           (name, tolerance_score, capacity_score, effective_risk_score, bound_by,
            experience_level, answers_json, market_context, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (name, tolerance_result["score"], capacity_score, combined["effective_risk_score"],
         combined["bound_by"], experience_level, answers_json, market_context, today),
    )

    return {
        "id": cursor.lastrowid,
        "name": name,
        "tolerance_score": tolerance_result["score"],
        "capacity_score": capacity_score,
        "raw_effective": combined["raw_effective"],
        "effective_risk_score": combined["effective_risk_score"],
        "bound_by": combined["bound_by"],
        "experience_level": experience_level,
        "market_context": market_context,
        "created_at": today,
    }


def get_latest_profile_version(name: str = "default") -> dict | None:
    """Returns the most recent investor_profile_versions row for name, or
    None if no version has ever been saved under that name."""
    row = connection.fetchone(
        """SELECT * FROM investor_profile_versions
           WHERE name=? ORDER BY created_at DESC, id DESC LIMIT 1""",
        (name,),
    )
    return dict(row) if row else None


def get_profile_history(name: str = "default") -> list[dict]:
    """All versions for name, oldest to newest."""
    rows = connection.fetchall(
        "SELECT * FROM investor_profile_versions WHERE name=? ORDER BY created_at ASC, id ASC",
        (name,),
    )
    return [dict(r) for r in rows]


def list_profile_names() -> list[str]:
    """All distinct account names that have at least one saved version."""
    rows = connection.fetchall("SELECT DISTINCT name FROM investor_profile_versions")
    return [r["name"] for r in rows]


def _trailing_spy_return(as_of_date: str) -> float | None:
    """Trailing 13-week (config.RS_WINDOWS convention, ~90 calendar days)
    SPY return as a decimal fraction, for market-context snapshotting.
    Returns None if there isn't enough SPY history yet."""
    import config
    lookback = config.RS_WINDOWS["13w"]
    rows = connection.fetchall(
        "SELECT adj_close FROM prices WHERE ticker='SPY' AND date<=? ORDER BY date DESC LIMIT ?",
        (as_of_date, lookback + 1),
    )
    if len(rows) < lookback + 1:
        return None
    prices = [r["adj_close"] for r in rows]
    return (prices[0] - prices[-1]) / prices[-1]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_investor_profile.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add portfolio/investor_profile.py tests/unit/test_investor_profile.py
git commit -m "feat: rewrite portfolio/investor_profile.py for versioned, multi-account, dual-scored profiles"
```

---

## Task 4: `portfolio/investor_goals.py` — versioned goal tracking

**Files:**
- Create: `portfolio/investor_goals.py`
- Test: `tests/unit/test_investor_goals.py`

**Interfaces:**
- Produces (for Tasks 6, 7, 9): `save_goal_version(profile_name, goal_name, target_amount, target_date, capital_allocated, status="active") -> dict`; `get_latest_goal(profile_name, goal_name) -> dict | None`; `get_active_goals(profile_name) -> list[dict]` (latest version of every goal under `profile_name` with `status == "active"`); `horizon_years(target_date: str, as_of_date: str = None) -> float`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_investor_goals.py`:

```python
"""
Unit tests for portfolio/investor_goals.py.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def test_save_goal_version_persists_and_returns_row(tmp_db):
    from portfolio import investor_goals

    result = investor_goals.save_goal_version(
        "default", "retirement", target_amount=500_000, target_date="2050-01-01",
        capital_allocated=10_000,
    )

    assert result["profile_name"] == "default"
    assert result["goal_name"] == "retirement"
    assert result["target_amount"] == pytest.approx(500_000)
    assert result["status"] == "active"
    assert "id" in result


def test_save_goal_version_rejects_non_positive_target_amount(tmp_db):
    from portfolio import investor_goals
    with pytest.raises(ValueError, match="target_amount"):
        investor_goals.save_goal_version("default", "retirement", 0, "2050-01-01", 10_000)


def test_save_goal_version_rejects_negative_capital_allocated(tmp_db):
    from portfolio import investor_goals
    with pytest.raises(ValueError, match="capital_allocated"):
        investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", -1)


def test_save_goal_version_rejects_malformed_target_date(tmp_db):
    from portfolio import investor_goals
    with pytest.raises(ValueError, match="target_date"):
        investor_goals.save_goal_version("default", "retirement", 500_000, "not-a-date", 10_000)


def test_save_goal_version_is_insert_only(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("default", "retirement", 550_000, "2050-01-01", 12_000)

    rows = connection.fetchall(
        "SELECT * FROM investor_goal_versions WHERE profile_name='default' AND goal_name='retirement'",
        db_path=tmp_db,
    )
    assert len(rows) == 2


def test_get_latest_goal_returns_most_recent_version(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("default", "retirement", 550_000, "2050-01-01", 12_000)

    latest = investor_goals.get_latest_goal("default", "retirement")
    assert latest["target_amount"] == pytest.approx(550_000)
    assert latest["capital_allocated"] == pytest.approx(12_000)


def test_get_latest_goal_returns_none_when_no_goal_saved(tmp_db):
    from portfolio import investor_goals
    assert investor_goals.get_latest_goal("default", "nonexistent") is None


def test_get_active_goals_excludes_achieved_and_abandoned(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("default", "house", 50_000, "2028-01-01", 20_000)
    investor_goals.save_goal_version("default", "house", 50_000, "2028-01-01", 20_000, status="achieved")

    active = investor_goals.get_active_goals("default")
    names = {g["goal_name"] for g in active}
    assert names == {"retirement"}


def test_get_active_goals_scoped_to_one_account(tmp_db):
    from portfolio import investor_goals

    investor_goals.save_goal_version("cassia-default", "retirement", 500_000, "2050-01-01", 10_000)
    investor_goals.save_goal_version("parents-jean", "retirement", 300_000, "2035-01-01", 50_000)

    cassia_goals = investor_goals.get_active_goals("cassia-default")
    assert len(cassia_goals) == 1
    assert cassia_goals[0]["capital_allocated"] == pytest.approx(10_000)


def test_horizon_years_derives_from_target_date():
    from portfolio import investor_goals
    assert investor_goals.horizon_years("2036-09-01", as_of_date="2026-09-01") == pytest.approx(10.0, abs=0.01)


def test_horizon_years_handles_partial_years():
    from portfolio import investor_goals
    assert investor_goals.horizon_years("2029-03-01", as_of_date="2026-09-01") == pytest.approx(2.5, abs=0.05)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_investor_goals.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'portfolio.investor_goals'`

- [ ] **Step 3: Write the implementation**

Create `portfolio/investor_goals.py`:

```python
"""
Versioned goal tracking — every edit (amount, date, capital, or status)
inserts a new investor_goal_versions row, never overwrites (ADR-36).
horizon_years is always derived from target_date, never stored, so it's
always current (§18 PRD addendum, FR-005).
"""
from datetime import date, datetime

from db import connection

_VALID_STATUSES = ("active", "achieved", "abandoned")


def save_goal_version(
    profile_name: str,
    goal_name: str,
    target_amount: float,
    target_date: str,
    capital_allocated: float,
    status: str = "active",
) -> dict:
    """Insert a new version of profile_name's goal_name. Raises ValueError
    for a non-positive target_amount, negative capital_allocated, malformed
    target_date, or invalid status — before any write."""
    if target_amount <= 0:
        raise ValueError(f"target_amount must be positive, got {target_amount!r}")
    if capital_allocated < 0:
        raise ValueError(f"capital_allocated must be non-negative, got {capital_allocated!r}")
    if status not in _VALID_STATUSES:
        raise ValueError(f"Invalid status {status!r} — must be one of {_VALID_STATUSES}")
    try:
        datetime.strptime(target_date, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"target_date must be an ISO date (YYYY-MM-DD), got {target_date!r}")

    today = date.today().isoformat()
    cursor = connection.execute(
        """INSERT INTO investor_goal_versions
           (profile_name, goal_name, target_amount, target_date, capital_allocated, status, created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (profile_name, goal_name, target_amount, target_date, capital_allocated, status, today),
    )
    return {
        "id": cursor.lastrowid,
        "profile_name": profile_name,
        "goal_name": goal_name,
        "target_amount": target_amount,
        "target_date": target_date,
        "capital_allocated": capital_allocated,
        "status": status,
        "created_at": today,
    }


def get_latest_goal(profile_name: str, goal_name: str) -> dict | None:
    """Most recent version of profile_name's goal_name, or None."""
    row = connection.fetchone(
        """SELECT * FROM investor_goal_versions
           WHERE profile_name=? AND goal_name=? ORDER BY created_at DESC, id DESC LIMIT 1""",
        (profile_name, goal_name),
    )
    return dict(row) if row else None


def get_active_goals(profile_name: str) -> list[dict]:
    """Latest version of every goal under profile_name whose latest status
    is 'active'. A goal marked achieved/abandoned in its latest version is
    excluded, even though its earlier 'active' versions still exist in
    history."""
    goal_names = connection.fetchall(
        "SELECT DISTINCT goal_name FROM investor_goal_versions WHERE profile_name=?",
        (profile_name,),
    )
    active = []
    for r in goal_names:
        latest = get_latest_goal(profile_name, r["goal_name"])
        if latest and latest["status"] == "active":
            active.append(latest)
    return active


def horizon_years(target_date: str, as_of_date: str = None) -> float:
    """Years between as_of_date (default: today) and target_date, as a
    float (partial years included). Can be negative if target_date is
    already past."""
    today = as_of_date or date.today().isoformat()
    target = datetime.strptime(target_date, "%Y-%m-%d").date()
    as_of = datetime.strptime(today, "%Y-%m-%d").date()
    return (target - as_of).days / 365.25
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_investor_goals.py -v`
Expected: PASS (11 tests)

- [ ] **Step 5: Commit**

```bash
git add portfolio/investor_goals.py tests/unit/test_investor_goals.py
git commit -m "feat: add portfolio/investor_goals.py — versioned, multi-account goal tracking"
```

---

## Task 5: `portfolio/allocation_rules.py` — continuous score-driven curve

**Files:**
- Modify: `portfolio/allocation_rules.py` (full rewrite)
- Modify: `tests/unit/test_allocation_rules.py` (full rewrite — old tests target the removed string/bucket interface)

**Interfaces:**
- Consumes: nothing (pure function module, same as before)
- Produces (for Task 7): `recommend_split(effective_risk_score: float, horizon_years: float) -> float`

- [ ] **Step 1: Write the failing tests**

Replace the full contents of `tests/unit/test_allocation_rules.py`:

```python
"""
Unit tests for portfolio/allocation_rules.py (continuous curve, ADR-38).
Pure function, no DB, no mocking needed.
"""
import pytest


def test_recommend_split_base_curve_at_score_zero_and_hundred():
    from portfolio import allocation_rules
    # base = 0.10 + (score/100)*0.85, at horizon=7 (adjustment 0.0)
    assert allocation_rules.recommend_split(0.0, 7) == pytest.approx(0.10)
    assert allocation_rules.recommend_split(100.0, 7) == pytest.approx(0.95)


def test_recommend_split_worked_example_matches_spec():
    from portfolio import allocation_rules
    # pm/prd.md's worked example: score=60, horizon=3 -> 0.51
    assert allocation_rules.recommend_split(60.0, 3) == pytest.approx(0.51, abs=0.001)


def test_recommend_split_rounds_score_to_nearest_five_deadband():
    from portfolio import allocation_rules
    # 59 and 61 both round to 60 (round(59/5)*5=60, round(61/5)*5=60) -> identical output.
    # NOTE: 61 and 63 do NOT both round to 60 (63/5=12.6 rounds to 13*5=65) -- don't use that pair.
    a = allocation_rules.recommend_split(59.0, 7)
    b = allocation_rules.recommend_split(61.0, 7)
    assert a == pytest.approx(b)


def test_recommend_split_horizon_adjustment_anchors_at_or_above_three_years():
    from portfolio import allocation_rules
    # score=50 -> base = 0.10 + 0.50*0.85 = 0.525. Only horizons >= 3 are
    # checked here, since horizons < 3 trigger the near-term hard ceiling
    # (tested separately below) which would otherwise mask the raw anchor math.
    score = 50.0
    assert allocation_rules.recommend_split(score, 3) == pytest.approx(0.525 - 0.10, abs=0.001)
    assert allocation_rules.recommend_split(score, 7) == pytest.approx(0.525 + 0.0, abs=0.001)
    assert allocation_rules.recommend_split(score, 15) == pytest.approx(0.525 + 0.10, abs=0.001)
    assert allocation_rules.recommend_split(score, 30) == pytest.approx(0.525 + 0.10, abs=0.001)  # capped beyond 15


def test_recommend_split_interpolates_between_anchors():
    from portfolio import allocation_rules
    score = 50.0  # base = 0.525
    # halfway between 3y (-0.10) and 7y (0.0) is 5y -> -0.05
    assert allocation_rules.recommend_split(score, 5) == pytest.approx(0.525 - 0.05, abs=0.005)


def test_recommend_split_near_term_hard_ceiling_overrides_high_score():
    from portfolio import allocation_rules
    # score=100, horizon=2 (<3y): base+adj would be 0.95-0.20=0.75, but the
    # near-term ceiling caps it at 0.30 regardless of score
    assert allocation_rules.recommend_split(100.0, 2) == pytest.approx(0.30)


def test_recommend_split_near_term_ceiling_does_not_apply_at_exactly_three_years():
    from portfolio import allocation_rules
    # at exactly 3 years the ceiling should NOT apply (only strictly < 3)
    score = 100.0  # base=0.95, horizon_adj(3)=-0.10 -> 0.85, well above 0.30
    assert allocation_rules.recommend_split(score, 3) == pytest.approx(0.85)


def test_recommend_split_clamps_to_valid_range():
    from portfolio import allocation_rules
    assert allocation_rules.recommend_split(0.0, 0) <= 0.95
    assert allocation_rules.recommend_split(0.0, 0) >= 0.05


def test_recommend_split_rejects_out_of_range_score():
    from portfolio import allocation_rules
    with pytest.raises(ValueError, match="effective_risk_score"):
        allocation_rules.recommend_split(101.0, 10)
    with pytest.raises(ValueError, match="effective_risk_score"):
        allocation_rules.recommend_split(-1.0, 10)


def test_recommend_split_negative_horizon_treated_as_zero():
    from portfolio import allocation_rules
    # a goal whose target_date has already passed -> treat as horizon 0
    assert allocation_rules.recommend_split(50.0, -2) == allocation_rules.recommend_split(50.0, 0)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_allocation_rules.py -v`
Expected: FAIL — `TypeError: recommend_split() takes 2 positional arguments but ...` (old signature is `(risk_tolerance: str, horizon_years: int)`)

- [ ] **Step 3: Write the implementation**

Replace the full contents of `portfolio/allocation_rules.py`:

```python
"""
Continuous, score-driven mapping from an investor's effective risk score
and a goal's horizon to the fraction of that goal's capital allocated to
the optimal risky portfolio vs. the risk-free asset (cash / T-bills, not
purchased by this tool) — the goal-specific half of the two-fund
separation theorem. Replaces the old 3-bucket (conservative/moderate/
aggressive) lookup (ADR-38). The risky portfolio's own composition is
computed by portfolio/optimizer.py, not here.
"""

# (horizon_years, adjustment) anchor points — same tuning as the old
# discrete buckets (conservative/moderate/aggressive +/- these values),
# now interpolated between rather than jumped between, so there are no
# cliff effects except at the near-term hard ceiling below.
_HORIZON_ANCHORS = [(0, -0.20), (3, -0.10), (7, 0.0), (15, 0.10)]

_NEAR_TERM_HORIZON_YEARS = 3
_NEAR_TERM_CEILING = 0.30
_MIN_FRACTION = 0.05
_MAX_FRACTION = 0.95


def _horizon_adjustment(horizon_years: float) -> float:
    h = max(0.0, horizon_years)
    if h >= _HORIZON_ANCHORS[-1][0]:
        return _HORIZON_ANCHORS[-1][1]
    for (x0, y0), (x1, y1) in zip(_HORIZON_ANCHORS, _HORIZON_ANCHORS[1:]):
        if x0 <= h <= x1:
            t = (h - x0) / (x1 - x0)
            return y0 + t * (y1 - y0)
    return _HORIZON_ANCHORS[0][1]  # h < 0 already clamped to 0.0 above, unreachable in practice


def recommend_split(effective_risk_score: float, horizon_years: float) -> float:
    """
    Returns the fraction (0.0-1.0) of a goal's capital to allocate to the
    optimal risky portfolio; the remainder goes to the risk-free asset.
    effective_risk_score must be 0-100 (raises ValueError otherwise).
    Negative horizon_years (a goal whose target_date already passed) is
    treated as 0. Goals under 3 years get a hard ceiling of 0.30 regardless
    of score. Final result clamped to [0.05, 0.95].
    """
    if not (0 <= effective_risk_score <= 100):
        raise ValueError(f"effective_risk_score must be 0-100, got {effective_risk_score!r}")

    rounded_score = round(effective_risk_score / 5) * 5
    base = 0.10 + (rounded_score / 100) * 0.85
    final = base + _horizon_adjustment(horizon_years)

    if horizon_years < _NEAR_TERM_HORIZON_YEARS:
        final = min(final, _NEAR_TERM_CEILING)

    return round(min(max(final, _MIN_FRACTION), _MAX_FRACTION), 4)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_allocation_rules.py -v`
Expected: PASS (10 tests)

- [ ] **Step 5: Commit**

```bash
git add portfolio/allocation_rules.py tests/unit/test_allocation_rules.py
git commit -m "feat: rewrite portfolio/allocation_rules.py for continuous score-driven curve"
```

---

## Task 6: `portfolio/goal_funding.py` — required-risk reconciliation

**Files:**
- Create: `portfolio/goal_funding.py`
- Test: `tests/unit/test_goal_funding.py`

**Interfaces:**
- Consumes: nothing new at call time — receives already-fetched profile/goal version dicts (Tasks 3, 4) from its caller (Task 7); reads/writes `goal_funding_checks` directly
- Produces (for Task 7): `check_goal_funding(profile_version: dict, goal_version: dict, supported_return: float, as_of_date: str = None) -> dict` — computes, persists, and returns `{"implied_required_return": float, "supported_return": float, "is_underfunded": bool, "warning": str | None}`

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_goal_funding.py`:

```python
"""
Unit tests for portfolio/goal_funding.py (required-risk reconciliation, ADR-39).
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


_PROFILE_VERSION = {"id": 1, "name": "default", "effective_risk_score": 60.0}
_GOAL_VERSION = {
    "id": 1, "profile_name": "default", "goal_name": "retirement",
    "target_amount": 20_000.0, "target_date": "2036-09-01", "capital_allocated": 10_000.0,
}


def test_check_goal_funding_computes_implied_required_return(tmp_db):
    from portfolio import goal_funding
    # doubling 10,000 -> 20,000 over 10 years: (2)^(1/10) - 1 ~= 0.0718
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.10, as_of_date="2026-09-01",
    )
    assert result["implied_required_return"] == pytest.approx(0.0718, abs=0.001)


def test_check_goal_funding_not_underfunded_when_supported_return_exceeds_required(tmp_db):
    from portfolio import goal_funding
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.10, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is False
    assert result["warning"] is None


def test_check_goal_funding_flags_underfunded_when_required_exceeds_supported(tmp_db):
    from portfolio import goal_funding
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.03, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is True
    assert result["warning"] is not None
    assert "retirement" in result["warning"]


def test_check_goal_funding_persists_a_row_referencing_exact_versions(tmp_db):
    from portfolio import goal_funding
    goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=0.10, as_of_date="2026-09-01",
    )

    row = connection.fetchone(
        "SELECT * FROM goal_funding_checks WHERE profile_name='default' AND goal_name='retirement'",
        db_path=tmp_db,
    )
    assert row["profile_version_id"] == 1
    assert row["goal_version_id"] == 1
    assert row["as_of_date"] == "2026-09-01"
    assert row["is_underfunded"] == 0


def test_check_goal_funding_handles_zero_capital_allocated_as_fully_underfunded(tmp_db):
    from portfolio import goal_funding
    goal_no_capital = {**_GOAL_VERSION, "capital_allocated": 0.0}
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, goal_no_capital, supported_return=0.10, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is True
    assert result["implied_required_return"] is None
    assert "no capital allocated" in result["warning"].lower()


def test_check_goal_funding_handles_none_supported_return(tmp_db):
    """optimizer.compute_optimal_risky_portfolio() can return None (no
    valid solution) -- supported_return of None must not crash, and must
    be treated as underfunded (0% supported growth)."""
    from portfolio import goal_funding
    result = goal_funding.check_goal_funding(
        _PROFILE_VERSION, _GOAL_VERSION, supported_return=None, as_of_date="2026-09-01",
    )
    assert result["is_underfunded"] is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_goal_funding.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'portfolio.goal_funding'`

- [ ] **Step 3: Write the implementation**

Create `portfolio/goal_funding.py`:

```python
"""
Required-risk reconciliation (ADR-39): given a goal's target amount, target
date, and allocated capital, computes the single fixed annual return that
would compound the capital to the target by that date (a deterministic
compound-growth solve, NOT a Monte Carlo simulation -- see pm/prd.md's
Non-Goals), compares it against the risky portfolio's estimated expected
return, and persists the result to goal_funding_checks, referencing the
exact profile version and goal version it was computed against.
"""
from datetime import date

from db import connection
from portfolio import investor_goals


def check_goal_funding(
    profile_version: dict,
    goal_version: dict,
    supported_return: float | None,
    as_of_date: str = None,
) -> dict:
    """
    profile_version/goal_version: dicts as returned by
    investor_profile.get_latest_profile_version() / investor_goals.get_latest_goal()
    (must include "id"). supported_return: the risky portfolio's
    expected_return at the profile's risk score (None if the optimizer
    found no valid solution -- treated as 0.0 supported growth).
    Returns {"implied_required_return": float | None, "supported_return": float,
    "is_underfunded": bool, "warning": str | None} and persists a row to
    goal_funding_checks.
    """
    today = as_of_date or date.today().isoformat()
    supported = supported_return if supported_return is not None else 0.0

    horizon = investor_goals.horizon_years(goal_version["target_date"], today)
    capital = goal_version["capital_allocated"]

    if capital <= 0:
        implied_required_return = None
        is_underfunded = True
        warning = (
            f"Goal {goal_version['goal_name']!r} has no capital allocated -- "
            f"it cannot be funded at all until capital is assigned to it."
        )
    elif horizon <= 0:
        implied_required_return = None
        is_underfunded = goal_version["target_amount"] > capital
        warning = (
            f"Goal {goal_version['goal_name']!r}'s target date has already passed."
            if is_underfunded else None
        )
    else:
        implied_required_return = (goal_version["target_amount"] / capital) ** (1 / horizon) - 1
        is_underfunded = implied_required_return > supported
        warning = (
            f"Goal {goal_version['goal_name']!r} needs an estimated "
            f"{implied_required_return:.1%} annual return to reach "
            f"${goal_version['target_amount']:,.0f} by {goal_version['target_date']}, "
            f"but the current risk profile supports an estimated {supported:.1%}. "
            f"Consider saving more, extending the timeline, or accepting the shortfall risk."
            if is_underfunded else None
        )

    connection.execute(
        """INSERT INTO goal_funding_checks
           (profile_name, goal_name, profile_version_id, goal_version_id, as_of_date,
            implied_required_return, supported_return, is_underfunded, warning, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (goal_version["profile_name"], goal_version["goal_name"],
         profile_version["id"], goal_version["id"], today,
         implied_required_return, supported, int(is_underfunded), warning,
         date.today().isoformat()),
    )

    return {
        "implied_required_return": implied_required_return,
        "supported_return": supported,
        "is_underfunded": is_underfunded,
        "warning": warning,
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_goal_funding.py -v`
Expected: PASS (6 tests)

- [ ] **Step 5: Commit**

```bash
git add portfolio/goal_funding.py tests/unit/test_goal_funding.py
git commit -m "feat: add portfolio/goal_funding.py — deterministic required-risk reconciliation"
```

---

## Task 7: `portfolio/recommend.py` — rewrite to work per-goal

**Files:**
- Modify: `portfolio/recommend.py` (full rewrite)
- Modify: `tests/unit/test_recommend.py` (full rewrite — old tests target the removed `(capital, risk_tolerance, horizon_years)` signature)

**Interfaces:**
- Consumes: `investor_profile.get_latest_profile_version(name) -> dict | None` (Task 3); `investor_goals.get_latest_goal(profile_name, goal_name) -> dict | None`, `.horizon_years(target_date, as_of_date) -> float` (Task 4); `allocation_rules.recommend_split(effective_risk_score, horizon_years) -> float` (Task 5); `goal_funding.check_goal_funding(profile_version, goal_version, supported_return, as_of_date) -> dict` (Task 6); `optimizer.compute_optimal_risky_portfolio(candidate_tickers, as_of_date, max_weight) -> dict | None` (unchanged, pre-existing)
- Produces: `recommend_portfolio(profile_name="default", goal_name=None, candidate_tickers=None, as_of_date=None, max_weight=1.0) -> dict` — same output shape as before (`risky_fraction`, `risk_free_fraction`, `risky_capital`, `risk_free_capital`, `risky_portfolio`, `positions`) plus a new `"funding_check"` key

- [ ] **Step 1: Write the failing tests**

Replace the full contents of `tests/unit/test_recommend.py`:

```python
"""
Unit tests for portfolio/recommend.py (per-goal, Investor Profile v2).
allocation_rules, optimizer, and goal_funding are mocked -- each has its
own test suite; investor_profile/investor_goals are exercised against a
real tmp_db since they're cheap, direct DB reads.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_profile_and_goal(tmp_db, profile_name="default", goal_name="retirement"):
    from portfolio import investor_profile, investor_goals
    investor_profile.save_profile_version(
        profile_name,
        {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2026-09-01",
    )
    investor_goals.save_goal_version(
        profile_name, goal_name, target_amount=20_000, target_date="2036-09-01", capital_allocated=10_000,
    )


def test_recommend_portfolio_composes_split_and_optimizer_correctly(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = {
            "weights": {"XLK": 0.7, "XLF": 0.3},
            "expected_return": 0.12, "volatility": 0.18, "sharpe": 0.5, "risk_free_rate_used": 0.04,
        }
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.12,
            "is_underfunded": False, "warning": None,
        }

        result = mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    assert result["risky_fraction"] == 0.6
    assert result["risk_free_fraction"] == pytest.approx(0.4)
    assert result["risky_capital"] == pytest.approx(6_000.0)   # 10,000 * 0.6
    assert result["risk_free_capital"] == pytest.approx(4_000.0)
    assert result["risky_portfolio"]["weights"] == {"XLK": 0.7, "XLF": 0.3}
    assert result["funding_check"]["is_underfunded"] is False

    positions_by_ticker = {p["ticker"]: p for p in result["positions"]}
    assert positions_by_ticker["XLK"]["dollar_amount"] == pytest.approx(4_200.0)   # 6000 * 0.7
    assert positions_by_ticker["XLF"]["dollar_amount"] == pytest.approx(1_800.0)   # 6000 * 0.3


def test_recommend_portfolio_falls_back_to_full_risk_free_when_optimizer_returns_none(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.6
        mock_opt.compute_optimal_risky_portfolio.return_value = None
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.0,
            "is_underfunded": True, "warning": "needs more risk",
        }

        result = mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    assert result["risky_portfolio"] is None
    assert result["risky_fraction"] == 0.0
    assert result["risk_free_capital"] == pytest.approx(10_000.0)
    assert result["positions"] == []


def test_recommend_portfolio_calls_allocation_rules_with_profile_score_and_derived_horizon(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)

    with patch("portfolio.recommend.allocation_rules") as mock_rules, \
         patch("portfolio.recommend.optimizer") as mock_opt, \
         patch("portfolio.recommend.goal_funding") as mock_funding:
        mock_rules.recommend_split.return_value = 0.5
        mock_opt.compute_optimal_risky_portfolio.return_value = None
        mock_funding.check_goal_funding.return_value = {
            "implied_required_return": 0.07, "supported_return": 0.0,
            "is_underfunded": True, "warning": None,
        }

        mod.recommend_portfolio(profile_name="default", goal_name="retirement", as_of_date="2026-09-01")

    args = mock_rules.recommend_split.call_args.args
    assert args[0] == pytest.approx(65.0)  # tolerance (3+4+3+3)/20*100=65.0, capacity=100.0, min(65,100)=65, no prior -> 65.0
    assert args[1] == pytest.approx(10.0, abs=0.01)  # target_date 2036-09-01 minus as_of 2026-09-01


def test_recommend_portfolio_raises_when_no_profile_saved(tmp_db):
    import portfolio.recommend as mod
    with pytest.raises(ValueError, match="profile"):
        mod.recommend_portfolio(profile_name="nonexistent", goal_name="retirement")


def test_recommend_portfolio_raises_when_no_goal_saved(tmp_db):
    import portfolio.recommend as mod
    from portfolio import investor_profile
    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2026-09-01",
    )
    with pytest.raises(ValueError, match="goal"):
        mod.recommend_portfolio(profile_name="default", goal_name="nonexistent")


def test_recommend_portfolio_raises_when_goal_name_omitted(tmp_db):
    import portfolio.recommend as mod
    _seed_profile_and_goal(tmp_db)
    with pytest.raises(ValueError, match="goal_name"):
        mod.recommend_portfolio(profile_name="default")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_recommend.py -v`
Expected: FAIL — `TypeError: recommend_portfolio() got an unexpected keyword argument 'goal_name'`

- [ ] **Step 3: Write the implementation**

Replace the full contents of `portfolio/recommend.py`:

```python
"""
Top-level entry point for a full portfolio recommendation: given a saved
investor profile and one of its saved goals, computes the risky/risk-free
split (allocation_rules.py, driven by the profile's effective_risk_score
and the goal's derived horizon), the optimal risky portfolio (optimizer.py),
the required-risk reconciliation (goal_funding.py), and turns the
resulting weights into per-security dollar amounts.

Read-only / compute-only -- to actually commit this recommendation as open
positions, pass the returned weights and risky_capital to
position_sizing.build_allocation() explicitly, a separate, deliberate step.
This module never writes to portfolio_positions (it does write a
goal_funding_checks row via goal_funding.check_goal_funding(), which is a
read-derived audit record, not a position).

Both profile_name and goal_name must refer to already-saved records
(investor_profile.save_profile_version() / investor_goals.save_goal_version())
-- call those first via a Claude Code session.
"""
from datetime import date

import config
from portfolio import allocation_rules, goal_funding, investor_goals, investor_profile, optimizer

_DEFAULT_CANDIDATES = list(config.SECTOR_ETFS.values())  # 11 sector ETFs


def recommend_portfolio(
    profile_name: str = "default",
    goal_name: str = None,
    candidate_tickers: list[str] = None,
    as_of_date: str = None,
    max_weight: float = 1.0,
) -> dict:
    """
    Returns:
    {
        risky_fraction, risk_free_fraction,
        risky_capital, risk_free_capital,
        risky_portfolio: {weights, expected_return, volatility, sharpe, risk_free_rate_used} | None,
        positions: [{ticker, weight, dollar_amount}, ...],
        funding_check: {implied_required_return, supported_return, is_underfunded, warning},
    }
    risky_portfolio is None if the optimizer couldn't find a valid solution
    -- in that case positions is [] and the full capital amount is reported
    as risk_free_capital.

    Raises ValueError if goal_name is omitted, if no profile is saved under
    profile_name, or if no goal is saved under (profile_name, goal_name).
    """
    if goal_name is None:
        raise ValueError("goal_name is required -- recommend_portfolio() is per-goal in Investor Profile v2")

    profile = investor_profile.get_latest_profile_version(profile_name)
    if profile is None:
        raise ValueError(
            f"No saved profile named {profile_name!r} -- call "
            f"investor_profile.save_profile_version() first."
        )

    goal = investor_goals.get_latest_goal(profile_name, goal_name)
    if goal is None:
        raise ValueError(
            f"No saved goal named {goal_name!r} under profile {profile_name!r} -- call "
            f"investor_goals.save_goal_version() first."
        )

    as_of = as_of_date or date.today().isoformat()
    candidates = candidate_tickers or _DEFAULT_CANDIDATES
    horizon = investor_goals.horizon_years(goal["target_date"], as_of)

    risky_fraction = allocation_rules.recommend_split(profile["effective_risk_score"], horizon)
    capital = goal["capital_allocated"]
    risky_capital = round(capital * risky_fraction, 2)
    risk_free_capital = round(capital - risky_capital, 2)

    risky_portfolio = optimizer.compute_optimal_risky_portfolio(
        candidates, as_of_date=as_of, max_weight=max_weight,
    )

    positions = []
    if risky_portfolio:
        for ticker, weight in risky_portfolio["weights"].items():
            positions.append({
                "ticker": ticker,
                "weight": weight,
                "dollar_amount": round(risky_capital * weight, 2),
            })
    else:
        risky_capital = 0.0
        risk_free_capital = capital
        risky_fraction = 0.0

    supported_return = risky_portfolio["expected_return"] if risky_portfolio else None
    funding_check = goal_funding.check_goal_funding(profile, goal, supported_return, as_of)

    return {
        "risky_fraction": risky_fraction,
        "risk_free_fraction": round(1 - risky_fraction, 2),
        "risky_capital": risky_capital,
        "risk_free_capital": risk_free_capital,
        "risky_portfolio": risky_portfolio,
        "positions": positions,
        "funding_check": funding_check,
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_recommend.py -v`
Expected: PASS (6 tests)

- [ ] **Step 5: Run the full test suite**

Run: `python3 -m pytest -q`
Expected: All tests pass now — this is the first point since Task 1 that the full suite should be green again (Tasks 1-6 intentionally left `test_investor_profile.py`/`test_allocation_rules.py`/`test_recommend.py` broken until each was individually rewritten; this task rewrote the last of the three).

- [ ] **Step 6: Commit**

```bash
git add portfolio/recommend.py tests/unit/test_recommend.py
git commit -m "feat: rewrite portfolio/recommend.py to work per-goal (Investor Profile v2)"
```

---

## Task 8: Migration script — convert the one production `investor_profile` row, drop the old table

**Files:**
- Create: `migrate_investor_profile_v2.py` (repo root, one-time/manual script — follows `backfill_prices.py`'s existing convention)
- Test: `tests/unit/test_migrate_investor_profile_v2.py`

**Interfaces:**
- Consumes: `investor_profile.save_profile_version(...)` (Task 3), `investor_goals.save_goal_version(...)` (Task 4)
- Produces: nothing consumed by later tasks — this is a terminal, one-time script

- [ ] **Step 1: Write the failing test**

Create `tests/unit/test_migrate_investor_profile_v2.py`:

```python
"""
Unit tests for migrate_investor_profile_v2.py. Seeds an old-style
investor_profile row directly (bypassing schema.sql, since Task 1 already
removed that table's declaration -- this test creates it manually to
simulate a pre-migration live database), runs the migration, and checks
the new rows + that the old table is dropped.
"""
from unittest.mock import patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db_with_old_profile(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    # Simulate a pre-migration database: manually recreate the old table
    # schema.sql no longer declares (Task 1), then seed it with the one
    # real production row.
    conn = connection.get_connection(str(db_path))
    conn.execute(
        """CREATE TABLE investor_profile (
               name TEXT PRIMARY KEY, capital REAL NOT NULL,
               risk_tolerance TEXT NOT NULL, horizon_years INTEGER NOT NULL,
               updated_at TEXT NOT NULL
           )"""
    )
    conn.execute(
        "INSERT INTO investor_profile VALUES ('default', 10000.0, 'moderate', 3, '2026-08-28')"
    )
    conn.commit()
    conn.close()
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def test_migration_creates_a_profile_version_for_each_old_row(tmp_db_with_old_profile):
    import migrate_investor_profile_v2 as migrate
    from portfolio import investor_profile

    migrate.run()

    version = investor_profile.get_latest_profile_version("default")
    assert version is not None
    assert 0 <= version["effective_risk_score"] <= 100


def test_migration_creates_a_default_goal_from_capital_and_horizon(tmp_db_with_old_profile):
    import migrate_investor_profile_v2 as migrate
    from portfolio import investor_goals

    migrate.run()

    goal = investor_goals.get_latest_goal("default", "general")
    assert goal is not None
    assert goal["capital_allocated"] == pytest.approx(10_000.0)
    # target_date should be ~3 years out (the old horizon_years) from migration day
    horizon = investor_goals.horizon_years(goal["target_date"])
    assert horizon == pytest.approx(3.0, abs=0.05)
    # target_amount should assume a modest 7%/yr growth target over that horizon
    assert goal["target_amount"] == pytest.approx(10_000.0 * (1.07 ** 3), rel=0.01)


def test_migration_drops_the_old_investor_profile_table(tmp_db_with_old_profile):
    import migrate_investor_profile_v2 as migrate

    migrate.run()

    tables = {r["name"] for r in connection.fetchall(
        "SELECT name FROM sqlite_master WHERE type='table'", db_path=tmp_db_with_old_profile
    )}
    assert "investor_profile" not in tables


def test_migration_is_a_noop_when_old_table_does_not_exist(tmp_path):
    """A fresh database that never had the old table (e.g. a brand-new
    setup.py run after this change ships) must not error."""
    import migrate_investor_profile_v2 as migrate

    db_path = tmp_path / "fresh.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        migrate.run()  # must not raise
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m pytest tests/unit/test_migrate_investor_profile_v2.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'migrate_investor_profile_v2'`

- [ ] **Step 3: Write the implementation**

Create `migrate_investor_profile_v2.py` at the repo root:

```python
"""
One-time migration: converts the old single-row investor_profile table
into Investor Profile v2's versioned model, then drops the old table.

Cassia's real sub-question answers were never collected under v1 (it only
ever asked for a self-picked risk_tolerance label), so this backfills a
reasonable one-time default for both surveys rather than fabricating false
precision (see pm/prd.md's Dependencies & Risks) -- re-take the real
questionnaire immediately after this runs to replace it with a genuine
scored version. The migrated goal's target_amount assumes a modest 7%/yr
growth target over the old horizon_years, since v1 never collected a real
target amount either -- update it with real numbers via
investor_goals.save_goal_version() once you know them.

Not scheduled -- run manually once:
    python3 -m migrate_investor_profile_v2
"""
import logging
from datetime import date, timedelta

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("migrate_investor_profile_v2")

from db import connection
from portfolio import investor_goals, investor_profile

# A moderate-ish default answer set, used only as a one-time backfill --
# see module docstring. Re-take the real questionnaire after migrating.
_DEFAULT_TOLERANCE_ANSWERS = {"q1": "B", "q2": "C", "q3": "B", "q4": "B"}
_DEFAULT_CAPACITY_ANSWERS = {
    "income_stability": "variable", "emergency_fund_months": "3-6",
    "dependents": "1-2", "debt_to_income": "15-35%",
}
_ASSUMED_ANNUAL_GROWTH = 0.07


def run() -> None:
    # Ensure the v2 tables exist before inserting into them. Task 1 only
    # updated db/schema.sql -- nothing applies that file to an already-
    # existing live database automatically (only setup.py's one-time run
    # and test fixtures call init_schema()). This call is idempotent and
    # safe to re-run (CREATE TABLE IF NOT EXISTS + column migrations).
    connection.init_schema()

    rows = connection.fetchall(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='investor_profile'"
    )
    if not rows:
        logger.info("No old investor_profile table found -- nothing to migrate.")
        return

    old_rows = connection.fetchall("SELECT * FROM investor_profile")
    for old in old_rows:
        name = old["name"]
        version = investor_profile.save_profile_version(
            name, _DEFAULT_TOLERANCE_ANSWERS, _DEFAULT_CAPACITY_ANSWERS,
            experience_level="some", investment_objective="growth",
        )
        logger.info(
            "Migrated profile %r -> effective_risk_score=%.1f (backfilled default answers -- re-take the real questionnaire)",
            name, version["effective_risk_score"],
        )

        target_date = (date.today() + timedelta(days=int(old["horizon_years"] * 365.25))).isoformat()
        target_amount = old["capital"] * ((1 + _ASSUMED_ANNUAL_GROWTH) ** old["horizon_years"])
        investor_goals.save_goal_version(
            name, "general", target_amount=target_amount, target_date=target_date,
            capital_allocated=old["capital"],
        )
        logger.info(
            "Created goal 'general' for %r: capital=$%.2f, target=$%.2f by %s (assumed %.0f%%/yr growth -- update with real numbers)",
            name, old["capital"], target_amount, target_date, _ASSUMED_ANNUAL_GROWTH * 100,
        )

    connection.execute("DROP TABLE investor_profile")
    logger.info("Dropped old investor_profile table. Migration complete.")


if __name__ == "__main__":
    run()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_migrate_investor_profile_v2.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add migrate_investor_profile_v2.py tests/unit/test_migrate_investor_profile_v2.py
git commit -m "feat: add one-time migration script for the old investor_profile row"
```

- [ ] **Step 6: Run the migration against the real live database**

This step touches production data -- confirm with Cassia before running it outside of a test. Once confirmed:

Run: `python3 -m migrate_investor_profile_v2`
Expected output: log lines confirming the `default` profile and `general` goal were created, and `investor_profile` was dropped. Verify directly:
```bash
sqlite3 db/research.db "SELECT name, effective_risk_score, bound_by FROM investor_profile_versions;"
sqlite3 db/research.db "SELECT profile_name, goal_name, target_amount, target_date, capital_allocated FROM investor_goal_versions;"
sqlite3 db/research.db "SELECT name FROM sqlite_master WHERE type='table' AND name='investor_profile';"  # should return nothing
```

---

## Task 9: `jobs/health_check.py` — staleness triggers across every managed account

**Files:**
- Modify: `jobs/health_check.py`
- Modify: `tests/unit/test_health_check.py`

**Interfaces:**
- Consumes: `investor_profile.list_profile_names() -> list[str]`, `.get_latest_profile_version(name) -> dict | None`, `._trailing_spy_return(as_of_date) -> float | None` (Task 3); `investor_goals.get_active_goals(profile_name) -> list[dict]`, `.horizon_years(target_date, as_of_date) -> float` (Task 4)
- Produces: extends `health_check.run()`'s existing return value (a list of flagged strings) and its existing `alerts`-table-writing side effect with three new alert types: `profile_review_due`, `goal_approaching`, `market_shock_review_suggested`

- [ ] **Step 1: Read the existing file to see the exact insertion points**

Run: `sed -n '1,60p' jobs/health_check.py` and read the rest of the file (it's short) before writing the diff below — this task's steps assume the existing `_EXPECTED_CADENCE` dict and `run()` function structure already described in this plan's Global Constraints section; confirm the exact current line numbers before editing, since earlier tasks in this plan don't touch this file and its line numbers are unchanged from the codebase's current state.

- [ ] **Step 2: Write the failing tests**

Append to `tests/unit/test_health_check.py` (read the existing file first to match its fixture/import style exactly):

```python
def test_run_flags_profile_review_due_after_twelve_months(tmp_db):
    from db import connection as conn_mod
    from portfolio import investor_profile
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2025-01-01",
    )

    flagged = health_check.run()

    assert any("profile_review_due" in f or "default" in f for f in flagged)
    row = conn_mod.fetchone(
        "SELECT * FROM alerts WHERE alert_type='profile_review_due'", db_path=tmp_db,
    )
    assert row is not None


def test_run_does_not_flag_profile_review_due_when_recently_scored(tmp_db):
    from datetime import date
    from portfolio import investor_profile
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=date.today().isoformat(),
    )

    health_check.run()

    from db import connection as conn_mod
    row = conn_mod.fetchone(
        "SELECT * FROM alerts WHERE alert_type='profile_review_due'", db_path=tmp_db,
    )
    assert row is None


def test_run_flags_goal_approaching_within_24_months(tmp_db):
    from datetime import date, timedelta
    from portfolio import investor_profile, investor_goals
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=date.today().isoformat(),
    )
    near_date = (date.today() + timedelta(days=400)).isoformat()  # ~13 months out
    investor_goals.save_goal_version("default", "house", 50_000, near_date, 20_000)

    health_check.run()

    from db import connection as conn_mod
    row = conn_mod.fetchone(
        "SELECT * FROM alerts WHERE alert_type='goal_approaching'", db_path=tmp_db,
    )
    assert row is not None
    assert "house" in row["message"]


def test_run_checks_every_managed_account_independently(tmp_db):
    from datetime import date
    from portfolio import investor_profile
    import jobs.health_check as health_check

    investor_profile.save_profile_version(
        "cassia-default", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date="2025-01-01",
    )
    investor_profile.save_profile_version(
        "parents-jean", {"q1": "B", "q2": "C", "q3": "B", "q4": "B"},
        {"income_stability": "stable", "emergency_fund_months": "6+", "dependents": "0", "debt_to_income": "<15%"},
        "some", "growth", as_of_date=date.today().isoformat(),
    )

    health_check.run()

    from db import connection as conn_mod
    rows = conn_mod.fetchall(
        "SELECT * FROM alerts WHERE alert_type='profile_review_due'", db_path=tmp_db,
    )
    assert len(rows) == 1
    assert "cassia-default" in rows[0]["message"]
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_health_check.py -v -k "profile_review_due or goal_approaching or every_managed_account"`
Expected: FAIL — no `profile_review_due`/`goal_approaching` alerts are ever written by the current `run()`.

- [ ] **Step 4: Write the implementation**

In `jobs/health_check.py`, add these imports near the top (alongside the existing `from db import connection`):

```python
from datetime import date

from portfolio import investor_goals, investor_profile
```

Add these constants near `_EXPECTED_CADENCE`:

```python
_PROFILE_REVIEW_MONTHS = 12
_GOAL_APPROACHING_MONTHS = (12, 24)  # flag if within this window
_MARKET_SHOCK_THRESHOLD = 0.15  # absolute swing in trailing-13w SPY return
```

Add this function (place it near the existing per-job-type checking logic):

```python
def _check_investor_profiles() -> list[str]:
    """Staleness checks across every managed account (ADR-40/ADR-41):
    calendar (profile_review_due), goal-proximity (goal_approaching), and
    market-shock (market_shock_review_suggested). Writes to the existing
    alerts table; never modifies profile/goal data."""
    flagged = []
    today = date.today()
    today_iso = today.isoformat()
    current_spy_return = investor_profile._trailing_spy_return(today_iso)

    for name in investor_profile.list_profile_names():
        latest = investor_profile.get_latest_profile_version(name)
        if latest is None:
            continue

        scored_on = date.fromisoformat(latest["created_at"])
        months_stale = (today - scored_on).days / 30.44
        if months_stale >= _PROFILE_REVIEW_MONTHS:
            message = f"{name}: risk profile last scored {latest['created_at']} ({months_stale:.0f} months ago)"
            flagged.append(f"profile_review_due: {message}")
            _log_alert("profile_review_due", message)

        for goal in investor_goals.get_active_goals(name):
            horizon = investor_goals.horizon_years(goal["target_date"], today_iso)
            horizon_months = horizon * 12
            if 0 <= horizon_months <= _GOAL_APPROACHING_MONTHS[1]:
                message = f"{name}: goal {goal['goal_name']!r} targets {goal['target_date']} ({horizon_months:.0f} months away)"
                flagged.append(f"goal_approaching: {message}")
                _log_alert("goal_approaching", message)

        stored_context = latest.get("market_context")
        if stored_context is not None and current_spy_return is not None:
            if abs(current_spy_return - stored_context) > _MARKET_SHOCK_THRESHOLD:
                message = (
                    f"{name}: SPY trailing-13w return moved from {stored_context:.1%} "
                    f"(at last scoring) to {current_spy_return:.1%} -- consider revisiting"
                )
                flagged.append(f"market_shock_review_suggested: {message}")
                _log_alert("market_shock_review_suggested", message)

    return flagged


def _log_alert(alert_type: str, message: str) -> None:
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) VALUES (?,NULL,?,?,0)",
        (date.today().isoformat(), alert_type, message),
    )
```

Find `run()`'s existing loop over `_EXPECTED_CADENCE` and its `return flagged` line. Immediately before the `return flagged` line, add:

```python
    flagged.extend(_check_investor_profiles())
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_health_check.py -v`
Expected: PASS (all existing tests plus the 4 new ones)

- [ ] **Step 6: Run the full test suite one final time**

Run: `python3 -m pytest -q`
Expected: all tests pass.

- [ ] **Step 7: Commit**

```bash
git add jobs/health_check.py tests/unit/test_health_check.py
git commit -m "feat: extend jobs/health_check.py with Investor Profile v2 staleness triggers"
```

---

## Final Self-Review (completed while writing this plan, recorded here for the executor)

- **Spec coverage:** FR-001/002/003 -> Task 2; FR-004 -> Task 3; FR-005 -> Task 4; FR-006 -> Task 6; FR-007 -> Task 5; FR-008 -> Task 9; FR-009 -> presentation-layer only, no task (matches PRD's own note that this is "whatever interactively displays it," not a stored/computed value beyond what Task 3 already returns); FR-010 -> Task 8; FR-011 -> Tasks 3/4/9 (multi-account is load-bearing throughout, not a bolted-on task). All eleven Functional Requirements have a task.
- **Placeholder scan:** no TBD/TODO/"add error handling"/"similar to Task N" phrasing anywhere above — every step has real, complete code.
- **Type consistency checked:** `effective_risk_score`, `bound_by`, `tolerance_score`, `capacity_score` (Task 2 -> 3 -> 5 -> 7) match exactly across every task; `profile_version`/`goal_version` dicts (Task 3/4 -> 6 -> 7) are used with the same key names (`id`, `name`/`profile_name`, `goal_name`, `target_date`, `capital_allocated`, `effective_risk_score`) everywhere they're consumed.
- **Arithmetic re-verification (caught real bugs, fixed inline):** every test asserting a specific score/allocation value was independently recomputed against the actual scoring/curve formulas rather than trusted as originally drafted. This caught and fixed four real errors before handoff: (1) Task 2's "all-lowest-answers" test asserted 5.0 instead of the correct 20.0 (the floor is 20, not 0, since every question's minimum is 1pt not 0 — a 5th of the 0-100 scale is the true floor); (2) Task 3's persisted-scores test asserted 60.0 for an answer set that actually scores 65.0, in two places, plus the same 65.0/20.0 mistake repeated in the multi-account test; (3) Task 3's smoothing test asserted a "tolerance 5 / smoothed 43.0" narrative that was actually tolerance 20.0 / smoothed 52.0; (4) Task 5's "rounds to nearest 5" test claimed 61 and 63 both round to 60 — they don't (63 rounds to 65) — fixed to use 59/61; and its "horizon adjustment anchors" test asserted a value that the near-term hard ceiling (Task 5's own ADR-38 requirement) would actually override at horizon=0, silently making the test pass for the wrong reason — split into a ceiling-free anchors test (horizons >= 3 only) plus the pre-existing dedicated ceiling test. Also verified: Task 9's staleness tests use fixed past dates / relative `timedelta` offsets rather than wall-clock-coupled exact-date comparisons, so they don't share the exact-equality fragility this session separately found and fixed in `jobs/weekly.py`'s tests earlier — no changes needed there.
