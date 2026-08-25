# News Headline Ingestion & Sentiment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Populate a new `news_headlines` table nightly for `sp500` tickers via `yfinance`, and expose two helper functions that let a Claude Code session (not automation) classify sentiment on request.

**Architecture:** One new schema table (event/time-series shaped, keyed by `(ticker, story_id)`), one new ingestion module (`data/news_ingestion.py`) following the exact "fetch from yfinance, upsert with a natural dedup key, per-ticker error isolation" shape already used by `data/estimates_ingestion.py`, and one new step wired into `jobs/nightly.py`'s existing `run()` function. Sentiment classification is deliberately NOT automated — `get_unclassified_headlines()`/`record_classification()` are called interactively when asked, not from any job.

**Tech Stack:** Python, SQLite, yfinance, pytest with `unittest.mock`.

**Spec:** `dev/arch-design.md` §13 (ADR-17 through ADR-19) and `dev/tech-spec.md` §24. Task tracker: `dev/dev-plan.md` "Phase 0.6" section (tasks 0.6.1–0.6.5, which this plan implements).

## Global Constraints

- No new third-party dependencies — `yfinance` is already a dependency (used for prices, financials, estimates, fund info).
- No automated sentiment classification — `get_unclassified_headlines()`/`record_classification()` exist only to be called interactively; do not wire them into any job.
- All new ingestion code must follow the existing per-ticker try/except-continue pattern — one ticker's failure must never abort the batch.
- All DB access goes through `db/connection.py`'s `execute`/`fetchone`/`fetchall`/`executemany` — no raw `sqlite3.connect()` calls in new code.
- Tests use the `tmp_db` fixture pattern already established in `tests/unit/test_estimates_ingestion.py` (temp SQLite file + `patch.object(config, "DB_PATH", ...)`, mock `yfinance` via `patch.object(mod, "yf")`) — no network access in any unit test.
- Scoped to `sp500` only for this build (503 tickers) — do not widen scope to the full universe or attempt to build a "shortlist" concept; that depends on M1's screener, which doesn't exist yet.

---

### Task 1: Add `news_headlines` table to the schema

**Files:**
- Modify: `db/schema.sql`

**Interfaces:**
- Consumes: nothing.
- Produces: the `news_headlines` table with columns `(ticker, story_id, headline, summary, source, url, published_at, fetched_at, sentiment, relevance, classified_at)`, primary key `(ticker, story_id)`. Task 2's module writes to and reads from this table using exactly these column names.

- [ ] **Step 1: Add the table definition**

In `db/schema.sql`, find this exact text (the end of the `estimates` table definition, immediately followed by the `MACRO DATA` section header):

```sql
CREATE TABLE IF NOT EXISTS estimates (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    period_type     TEXT NOT NULL,  -- next_quarter / next_year
    eps_est         REAL,
    revenue_est     REAL,
    updated_date    TEXT NOT NULL,
    PRIMARY KEY (ticker, period_type)
);

-- ─────────────────────────────────────────────────────────────────
-- MACRO DATA
-- ─────────────────────────────────────────────────────────────────
```

Replace it with the same text plus a new `NEWS DATA` section inserted between the `estimates` table and the `MACRO DATA` header:

```sql
CREATE TABLE IF NOT EXISTS estimates (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    period_type     TEXT NOT NULL,  -- next_quarter / next_year
    eps_est         REAL,
    revenue_est     REAL,
    updated_date    TEXT NOT NULL,
    PRIMARY KEY (ticker, period_type)
);

-- ─────────────────────────────────────────────────────────────────
-- NEWS DATA
-- ─────────────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS news_headlines (
    ticker          TEXT NOT NULL REFERENCES securities(ticker),
    story_id        TEXT NOT NULL,        -- yfinance's content.id — stable across tickers sharing a story
    headline        TEXT NOT NULL,        -- content.title
    summary         TEXT,                 -- content.summary
    source          TEXT,                 -- content.provider.displayName
    url             TEXT,                 -- content.canonicalUrl.url
    published_at    TEXT NOT NULL,        -- content.pubDate, ISO 8601
    fetched_at      TEXT NOT NULL,
    sentiment       TEXT,                 -- positive / negative / neutral — NULL until classified
    relevance       REAL,                 -- 0.0-1.0 — NULL until classified
    classified_at   TEXT,                 -- NULL until classified
    PRIMARY KEY (ticker, story_id)
);

-- ─────────────────────────────────────────────────────────────────
-- MACRO DATA
-- ─────────────────────────────────────────────────────────────────
```

(The `MACRO DATA` header that used to follow `estimates` directly now follows `news_headlines` instead — it's not duplicated, just moved down by one table.)

Then, in the `INDEXES` section at the bottom of the file (after `idx_screener_runs_date`, the last existing index), add:

```sql

CREATE INDEX IF NOT EXISTS idx_news_headlines_unclassified
    ON news_headlines(ticker) WHERE sentiment IS NULL;
```

- [ ] **Step 2: Verify the schema loads cleanly**

Run:
```bash
python3 -c "
from db import connection
connection.init_schema(db_path='/tmp/schema_check.db')
"
sqlite3 /tmp/schema_check.db "PRAGMA table_info(news_headlines);"
rm /tmp/schema_check.db
```
Expected: `PRAGMA table_info` prints the 11 columns listed above (ticker, story_id, headline, summary, source, url, published_at, fetched_at, sentiment, relevance, classified_at) with no errors, and the temp file is removed after.

- [ ] **Step 3: Commit**

```bash
git add db/schema.sql
git commit -m "feat: add news_headlines table for news ingestion and sentiment"
```

---

### Task 2: Write `data/news_ingestion.py` with tests

**Files:**
- Create: `data/news_ingestion.py`
- Test: `tests/unit/test_news_ingestion.py`

**Interfaces:**
- Consumes: `db/connection.py`'s `execute(sql, params, db_path)`, `fetchall(sql, params, db_path)` (Task 1's `news_headlines` table).
- Produces:
  - `refresh(tickers: list[str]) -> dict` returning `{"inserted": int, "skipped": int, "failed": list[str]}` — Task 3 calls this.
  - `get_unclassified_headlines(limit: int = 50) -> list[dict]` — each dict has keys `ticker, story_id, headline, summary, source, url, published_at`. For interactive use only, no automated caller in this plan.
  - `record_classification(ticker: str, story_id: str, sentiment: str, relevance: float) -> None`, raises `ValueError` if `sentiment` is not one of `"positive"`/`"negative"`/`"neutral"`. For interactive use only, no automated caller in this plan.

- [ ] **Step 1: Write the failing tests**

Create `tests/unit/test_news_ingestion.py`:

```python
"""
Unit tests for data/news_ingestion.py.
All yfinance calls are mocked — no network access.
"""
from unittest.mock import MagicMock, patch

import pytest

import config
from db import connection


@pytest.fixture
def tmp_db(tmp_path):
    db_path = tmp_path / "test_research.db"
    connection.init_schema(db_path=str(db_path))
    with patch.object(config, "DB_PATH", str(db_path)):
        yield str(db_path)


def _seed_security(tmp_db, ticker):
    connection.execute(
        """INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at)
           VALUES (?, ?, 'equity', 1, '2026-01-01', '2026-01-01')""",
        (ticker, ticker),
        db_path=tmp_db,
    )


def _fake_news_item(story_id, title, summary="A summary.", source="Yahoo Finance",
                     url="https://example.com/story", pub_date="2026-08-24T12:00:00Z"):
    return {
        "id": story_id,
        "content": {
            "id": story_id,
            "title": title,
            "summary": summary,
            "pubDate": pub_date,
            "provider": {"displayName": source},
            "canonicalUrl": {"url": url},
        },
    }


def _fake_ticker(news_items: list) -> MagicMock:
    mock = MagicMock()
    mock.news = news_items
    return mock


def test_refresh_inserts_headlines_with_all_fields_mapped(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    item = _fake_news_item("story-1", "Apple unveils new Mac", summary="Details inside.",
                            source="Yahoo Finance", url="https://example.com/apple",
                            pub_date="2026-08-24T12:54:06Z")

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker([item])
        result = mod.refresh(["AAPL"])

    assert result["inserted"] == 1
    assert result["skipped"] == 0
    assert result["failed"] == []
    row = connection.fetchone(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert row["headline"] == "Apple unveils new Mac"
    assert row["summary"] == "Details inside."
    assert row["source"] == "Yahoo Finance"
    assert row["url"] == "https://example.com/apple"
    assert row["published_at"] == "2026-08-24T12:54:06Z"
    assert row["sentiment"] is None
    assert row["relevance"] is None
    assert row["classified_at"] is None


def test_refresh_is_idempotent_on_repeated_calls(tmp_db):
    """Calling refresh() twice with the same story must not duplicate or error."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    item = _fake_news_item("story-1", "Apple unveils new Mac")

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker([item])
        first = mod.refresh(["AAPL"])
        second = mod.refresh(["AAPL"])

    assert first["inserted"] == 1
    assert second["inserted"] == 0
    assert second["skipped"] == 1
    rows = connection.fetchall(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert len(rows) == 1


def test_refresh_isolates_per_ticker_failure(tmp_db):
    """One ticker's yf.Ticker(...).news raising must not prevent other tickers from being processed."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    _seed_security(tmp_db, "BROKEN")
    good_item = _fake_news_item("story-1", "Apple unveils new Mac")

    def _ticker_side_effect(ticker):
        if ticker == "BROKEN":
            raise Exception("network error")
        return _fake_ticker([good_item])

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.side_effect = _ticker_side_effect
        result = mod.refresh(["AAPL", "BROKEN"])

    assert result["inserted"] == 1
    assert result["failed"] == ["BROKEN"]
    row = connection.fetchone(
        "SELECT * FROM news_headlines WHERE ticker='AAPL' AND story_id='story-1'",
        db_path=tmp_db,
    )
    assert row is not None


def test_refresh_skips_item_with_no_story_id(tmp_db):
    """An item missing both content.id and a top-level id must be skipped, not crash the batch."""
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    bad_item = {"content": {"title": "No id here", "pubDate": "2026-08-24T12:00:00Z"}}
    good_item = _fake_news_item("story-1", "Apple unveils new Mac")

    with patch.object(mod, "yf") as mock_yf:
        mock_yf.Ticker.return_value = _fake_ticker([bad_item, good_item])
        result = mod.refresh(["AAPL"])

    assert result["inserted"] == 1
    rows = connection.fetchall("SELECT * FROM news_headlines WHERE ticker='AAPL'", db_path=tmp_db)
    assert len(rows) == 1


def test_get_unclassified_headlines_returns_oldest_first_and_respects_limit(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's2', 'Newer story', '2026-08-24T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Older story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )
    connection.execute(
        """INSERT INTO news_headlines
           (ticker, story_id, headline, published_at, fetched_at, sentiment, relevance, classified_at)
           VALUES ('AAPL', 's0', 'Already classified', '2026-08-19T00:00:00Z', '2026-08-24',
                   'positive', 0.9, '2026-08-24')""",
        db_path=tmp_db,
    )

    result = mod.get_unclassified_headlines(limit=1)

    assert len(result) == 1
    assert result[0]["story_id"] == "s1"
    assert result[0]["headline"] == "Older story"


def test_record_classification_writes_sentiment_relevance_and_timestamp(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    mod.record_classification("AAPL", "s1", "positive", 0.85)

    row = connection.fetchone(
        "SELECT sentiment, relevance, classified_at FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment"] == "positive"
    assert row["relevance"] == pytest.approx(0.85)
    assert row["classified_at"] is not None


def test_record_classification_rejects_invalid_sentiment(tmp_db):
    import data.news_ingestion as mod
    _seed_security(tmp_db, "AAPL")
    connection.execute(
        """INSERT INTO news_headlines (ticker, story_id, headline, published_at, fetched_at)
           VALUES ('AAPL', 's1', 'Some story', '2026-08-20T00:00:00Z', '2026-08-24')""",
        db_path=tmp_db,
    )

    with pytest.raises(ValueError, match="sentiment"):
        mod.record_classification("AAPL", "s1", "bullish", 0.5)

    row = connection.fetchone(
        "SELECT sentiment FROM news_headlines WHERE ticker='AAPL' AND story_id='s1'",
        db_path=tmp_db,
    )
    assert row["sentiment"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_news_ingestion.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'data.news_ingestion'`.

- [ ] **Step 3: Implement `data/news_ingestion.py`**

```python
"""
News headline ingestion — fetches yf.Ticker(ticker).news and upserts into
news_headlines. Classification (sentiment/relevance) is NOT automated —
get_unclassified_headlines()/record_classification() exist to be called
interactively (e.g. by a Claude Code session on request), never from a job.
"""
import logging
from datetime import date

import yfinance as yf

from db import connection

logger = logging.getLogger(__name__)

_VALID_SENTIMENTS = ("positive", "negative", "neutral")

_INSERT_SQL = """
INSERT OR IGNORE INTO news_headlines
    (ticker, story_id, headline, summary, source, url, published_at, fetched_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""


def refresh(tickers: list[str]) -> dict:
    """
    For each ticker, fetch yf.Ticker(ticker).news and upsert any new stories.
    INSERT OR IGNORE on (ticker, story_id) means already-seen stories are
    silently skipped, not re-fetched or re-summarized — this makes refresh()
    safe to call every night with no staleness gate needed.
    Returns {inserted, skipped, failed}.
    """
    today = date.today().isoformat()
    inserted = skipped = 0
    failed = []

    for ticker in tickers:
        try:
            items = yf.Ticker(ticker).news or []
        except Exception as exc:
            logger.warning("news_ingestion failed for %s: %s", ticker, exc)
            failed.append(ticker)
            continue

        for item in items:
            content = item.get("content", {})
            story_id = content.get("id") or item.get("id")
            title = content.get("title")
            if not story_id or not title:
                continue

            cursor = connection.execute(
                _INSERT_SQL,
                (
                    ticker,
                    story_id,
                    title,
                    content.get("summary"),
                    (content.get("provider") or {}).get("displayName"),
                    (content.get("canonicalUrl") or {}).get("url"),
                    content.get("pubDate"),
                    today,
                ),
            )
            if cursor.rowcount:
                inserted += 1
            else:
                skipped += 1

    logger.info(
        "news_ingestion.refresh: inserted=%d skipped=%d failed=%d",
        inserted, skipped, len(failed),
    )
    return {"inserted": inserted, "skipped": skipped, "failed": failed}


def get_unclassified_headlines(limit: int = 50) -> list[dict]:
    """
    Return up to `limit` rows where sentiment IS NULL, oldest published_at
    first. For interactive use: read these, classify each, then call
    record_classification() per row.
    """
    rows = connection.fetchall(
        """SELECT ticker, story_id, headline, summary, source, url, published_at
           FROM news_headlines
           WHERE sentiment IS NULL
           ORDER BY published_at ASC
           LIMIT ?""",
        (limit,),
    )
    return [dict(row) for row in rows]


def record_classification(ticker: str, story_id: str, sentiment: str, relevance: float) -> None:
    """
    Record a sentiment/relevance classification for one headline.
    sentiment must be one of 'positive'/'negative'/'neutral'.
    """
    if sentiment not in _VALID_SENTIMENTS:
        raise ValueError(
            f"Invalid sentiment {sentiment!r} — must be one of {_VALID_SENTIMENTS}"
        )
    connection.execute(
        """UPDATE news_headlines
           SET sentiment=?, relevance=?, classified_at=?
           WHERE ticker=? AND story_id=?""",
        (sentiment, relevance, date.today().isoformat(), ticker, story_id),
    )
```

Note: `connection.execute()` (see `db/connection.py`) returns the `sqlite3.Cursor` from the underlying `conn.execute(sql, params)` call before closing the connection — `cursor.rowcount` is readable immediately after `execute()` returns (it reflects the just-executed statement), so checking it works correctly even though the connection is closed inside `connection.execute()` before this function gets the cursor back.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_news_ingestion.py -v`
Expected: all 7 tests PASS.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -v`
Expected: all PASS (this is purely additive — a new module and a new table — nothing existing should be affected).

- [ ] **Step 6: Commit**

```bash
git add data/news_ingestion.py tests/unit/test_news_ingestion.py
git commit -m "feat: add news_ingestion module — fetch headlines, expose interactive classification helpers"
```

---

### Task 3: Wire `news_ingestion.refresh()` into `jobs/nightly.py`

**Files:**
- Modify: `jobs/nightly.py`
- Modify: `tests/unit/test_nightly.py`

**Interfaces:**
- Consumes: `news_ingestion.refresh(tickers: list[str]) -> dict` (Task 2).
- Produces: no new interface — `run()`'s behavior gains a new step, its signature is unchanged.

- [ ] **Step 1: Write the failing test**

Add to `tests/unit/test_nightly.py`:

```python
def test_run_calls_news_ingestion_refresh_with_sp500_tickers(tmp_db):
    """News ingestion must run every night, scoped to the sp500 tag."""
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")
    connection.execute(
        "INSERT INTO security_universe_tags (ticker, tag, added_date) VALUES ('AAPL', 'sp500', '2026-01-01')",
        db_path=tmp_db,
    )

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.return_value = {"inserted": 0, "skipped": 0, "failed": []}

        nightly.run(as_of_date="2026-08-25")

    mock_news.refresh.assert_called_once()
    called_tickers = mock_news.refresh.call_args.args[0]
    assert "AAPL" in called_tickers


def test_run_marks_partial_when_news_ingestion_fails(tmp_db):
    import jobs.nightly as nightly

    _seed_equity(tmp_db, "AAPL")

    with patch("jobs.nightly.price_ingestion") as mock_price, \
         patch("jobs.nightly.financial_ingestion") as mock_fin, \
         patch("jobs.nightly.estimates_ingestion") as mock_est, \
         patch("jobs.nightly.news_ingestion") as mock_news:
        mock_price.incremental_update.return_value = {"updated": 0, "skipped": 0, "failed": []}
        mock_fin.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_est.refresh.return_value = {"updated": 0, "skipped": 0, "failed": [], "budget_hit": False}
        mock_news.refresh.side_effect = Exception("yfinance down")

        nightly.run(as_of_date="2026-08-25")

    row = connection.fetchone(
        "SELECT status FROM job_log WHERE job_name='nightly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/unit/test_nightly.py -v -k news`
Expected: FAIL — `AttributeError: <module 'jobs.nightly'> does not have the attribute 'news_ingestion'` (nothing imports or calls it yet).

- [ ] **Step 3: Wire it in**

In `jobs/nightly.py`, update the import line:

```python
from data import price_ingestion, security_master, financial_ingestion, estimates_ingestion, news_ingestion
```

Update the module docstring's numbered step list:

```python
"""
Nightly job — runs after market close (scheduled 6:30 PM ET Mon–Fri).
1. Incremental price update for all active securities
2. Fundamentals + estimates rotation — full equity universe, oldest-first,
   budget-capped per run (Phase 0.5 — replaces the old Monday-only sp500 call)
3. News headline ingestion — sp500 only (Phase 0.6); classification is
   interactive, not automated, and happens outside this job
4. Daily security trend signals
5. Gap detection (runs inside price incremental update)
Logs all activity to job_log table.
"""
```

Add the new step in `run()`, after the fundamentals/estimates rotation block (after the `estimates_ingestion.refresh(...)` try/except) and before the `# 4. Security trend signals` comment (renumber that comment to `# 5.`):

```python
        # 4. News headline ingestion — sp500 only for now (ADR-19),
        #    classification happens separately, interactively
        try:
            news_result = news_ingestion.refresh(equity_tickers)
            logger.info(
                "News: inserted=%d skipped=%d failed=%d",
                news_result["inserted"], news_result["skipped"], len(news_result["failed"]),
            )
            if news_result["failed"]:
                job_status = "partial"
        except Exception as exc:
            job_status = "partial"
            logger.exception("news_ingestion.refresh failed: %s", exc)

        # 5. Security trend signals
```

`equity_tickers` is already populated at the top of `run()` via `security_master.get_active_tickers(universe="sp500")` — no new query needed.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/unit/test_nightly.py -v`
Expected: all PASS, including the two new tests.

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `python3 -m pytest tests/unit tests/integration -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add jobs/nightly.py tests/unit/test_nightly.py
git commit -m "feat: wire news_ingestion.refresh() into the nightly job, scoped to sp500"
```

---

### Task 4: Update `dev/dev-plan.md` checkboxes

**Files:**
- Modify: `dev/dev-plan.md`

**Interfaces:** none — documentation only.

- [ ] **Step 1: Mark completed tasks**

In `dev/dev-plan.md`'s "Phase 0.6" section, change `0.6.1` through `0.6.4`'s `⬜` to `✅` with a one-line completion note each (e.g. "Done 2026-08-25 — 7 tests passing"). Leave `0.6.5` (the live-DB verification step) as `⬜` — it can only be marked done after the branch is live and the next scheduled nightly run has actually populated `news_headlines`, which is outside this plan's scope to trigger (per the design, no manual trigger is needed — it happens automatically once merged).

- [ ] **Step 2: Commit**

```bash
git add dev/dev-plan.md
git commit -m "docs: mark Phase 0.6 build tasks complete in dev-plan.md"
```

---

## Self-Review Notes

- **Spec coverage:** Task 1 → tech-spec §24.1 (dev-plan 0.6.1). Task 2 → tech-spec §24.2 (dev-plan 0.6.2, 0.6.3). Task 3 → tech-spec §24.3 (dev-plan 0.6.4). Task 4 closes the loop; dev-plan 0.6.5 (live verification) is explicitly left unchecked since it depends on a live scheduled run that happens after this plan's commits land, not something to trigger manually.
- **Out-of-scope items respected:** no task builds automated classification, sentiment-trend, digest, or shortlist-narrowing — matching ADR-18/19 and the "explicitly out of scope" list in `dev/dev-plan.md`'s Phase 0.6 section.
- **Type consistency:** `refresh(tickers: list[str]) -> dict` with keys `inserted`/`skipped`/`failed` is used identically in Task 2's implementation, Task 2's tests, and Task 3's wiring/tests. `get_unclassified_headlines`/`record_classification` signatures match between Task 2's spec block and implementation.
