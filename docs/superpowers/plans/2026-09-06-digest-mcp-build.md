# Digest + MCP Server (Weeks 6-7) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the AI-formatter/thesis-cache library, the 10-tool MCP server, and the snapshot + digest reporting layer — the last unbuilt piece of M1 (dev/dev-plan.md Weeks 6-7) — and wire `reports/snapshot.py` into `jobs/weekly.py` so the pipeline finally produces a readable output and starts draining the 6,420-row undelivered `alerts` backlog.

**Architecture:** Two small library modules (`ai/formatter.py`, `ai/thesis.py`) sit underneath everything else. The MCP server (`mcp_server/`) exposes 8 read tools + `store_thesis` + `run_screener_now` to Claude Code over stdio. `reports/snapshot.py` (wired into `jobs/weekly.py`, automated, no AI) and `reports/digest.py` (on-demand only, shows cached AI theses) both reuse `mcp_server/tools/read_tools.py`'s query functions directly as plain Python imports — this is safe because `read_tools.py` itself never imports the `mcp` package (only `mcp_server/server.py` does), so `reports/` never depends on a running MCP server process.

**Tech Stack:** Python 3.14, sqlite3 (stdlib), Jinja2 3.1 (already installed), `mcp` Python SDK (NOT yet installed — `pip install mcp`), pytest 9.1 (already installed).

**Spec:** `dev/arch-design.md` (§2 module structure, §4 data flow, ADR-04/05/06/08), `dev/tech-spec.md` §11 (`ai/formatter.py`), §16 (`reports/digest.py`), `dev/dev-plan.md` Weeks 6-7. Read the reconciliation notes below before trusting those docs literally — two of them are stale or incomplete, corrected here.

## Reconciliation notes (read before starting — these override the specs above)

1. **`ai/thesis.py` is NOT what tech-spec §12 describes.** §12 was written before ADR-05 (arch-design.md §7) killed the automated-API-call design. There is no `async generate_one`/`generate_batch`, no Anthropic client call, no `asyncio`. The real interface (per dev-plan.md task 6.2 and ADR-05's own text: *"`ai/thesis.py` is retained as a library for hash computation and cache lookup — it is called by the `store_thesis` MCP handler"*) is exactly two functions: `check_cache(ticker, signal_hash) -> str | None` and `store(ticker, date, signal_hash, thesis_text) -> None`, plus the `THESIS_SYSTEM_PROMPT` constant (kept only so a future Claude Code skill can read it — never called from Python).

2. **`mcp_server/server.py`, `read_tools.py`, and `write_tools.py` have no tech-spec section at all** — grepped for `snapshot.py`, `mcp_server/server`, `read_tools`, `write_tools`, `get_pipeline_health`, `get_screener_output`, `store_thesis`, `run_screener_now`, `query_db` in `dev/tech-spec.md`: zero hits. Same for `reports/snapshot.py`. The only sources for these are arch-design.md's §4 data-flow diagram (which documents 3 of the 10 tools in detail: `get_pipeline_health`, `get_screener_output`, `store_thesis`) and dev-plan.md task 6.3's one-line names for the other 7. Every exact function signature below is this plan's own design, not a transcription — there was nothing to transcribe.

3. **ADR-06's hash field list excludes `sector`.** `ai/formatter.build_payload()` returns `sector` (tech-spec §11 keeps it, useful for display), but the SHA256 hash is computed over only the 10 fields ADR-06 names — `sector` is static classification metadata, not a signal, so including it would bust the theses cache every time a name's GICS classification is corrected, with zero signal change. `compute_hash()` filters to the ADR-06 field list internally.

4. **PDF rendering is out of scope for this plan.** `weasyprint` is not installed and has no system libs (`libpango`/`libcairo`) present on this machine — confirmed via `pip show weasyprint` (not found). ADR-04 already flags this as a setup dependency that "must be documented"; it never was. `reports/digest.py.render()` supports `format in ("markdown", "html")` only and raises `ValueError` on `"pdf"` with a message pointing at this gap. Wiring PDF back in is a follow-up once weasyprint + its system libs are actually installed.

5. **The `mcp` PyPI package is not installed.** No `requirements.txt` exists in this repo at all (checked — file doesn't exist, despite tech-spec §20 documenting one; dependencies are installed ad hoc into the environment, which is this project's actual established practice, not a gap this plan should fix). Task 6 installs `mcp` directly. The MCP Python SDK's public API has churned across versions (v1's `FastMCP` was renamed `MCPServer` in v2, per the SDK's own `docs/whats-new.md`) — the import names and `Client`/`call_tool` usage in Task 6 are sourced from Context7's current docs for `/modelcontextprotocol/python-sdk` as of 2026-09-06. **Before writing Task 6's tests**, run the one-line smoke check in Task 6 Step 1 to confirm these names still match whatever version `pip install mcp` actually resolves to.

6. **`reports/snapshot.py` and `reports/digest.py` degrade gracefully around modules that don't exist yet.** `tracking/performance.py` (writes `recommendations`), `tracking/thesis_integrity.py` (writes `alerts` with `alert_type='thesis_integrity'`), and `tracking/earnings_calendar.py` (writes `earnings_calendar`) are all still empty stubs — dev-plan.md Week 9-10, out of scope here. `build_snapshot_data`/`build_digest_data` read those same tables regardless; today they'll just come back empty. No code in this plan special-cases "empty" vs. "populated" — the queries are written once and Week 9-10's tables just start filling in later with zero changes needed here.

7. **`jobs/weekly.py` gets a new step 5 (`snapshot.render`), but `reports/digest.py` is never wired into any job.** Per arch-design.md's module responsibility table, `digest` is triggered "on-demand (Claude Code skill)" — no such skill exists yet (that's a separate, not-yet-built `/digest`-style skill, out of scope here). This plan makes `digest.build_digest_data`/`render` fully callable and tested; nothing currently calls them in production, same as `ai/thesis.store` before this plan (only reachable via the new MCP `store_thesis` tool).

## Global Constraints

- SHA256 hash field list (ADR-06, exact): `ticker`, `above_50ma`, `above_200ma`, `ma_alignment`, `rsi`, `macd_signal`, `rs_vs_sector`, `sector_rank`, `ev_ebitda_ttm`, `revenue_growth_ttm` — `json.dumps(fields, sort_keys=True)` then SHA256 hex digest.
- `computed_at`/timestamp convention: UTC ISO 8601, Z-suffixed (`"2026-09-06T12:00:00Z"`), matching `screener.py`'s existing `_write_screener_run` — never Python's default `+00:00` offset.
- All read tool handlers use `read_only=True` DB connections (ADR-08) — added to `db/connection.py` in Task 3, used everywhere in Task 4.
- `store_thesis` computes the signal hash server-side; it is never caller-supplied (ADR-08 consequence, preserves ADR-06 cache integrity).
- Test convention (already established in this codebase — follow it exactly, no exceptions): `tmp_path`-backed SQLite via `connection.init_schema(db_path=str(db_path))`, `from unittest.mock import patch` then `with patch.object(config, "DB_PATH", str(db_path)):` around the code under test. No CSV fixture files, no `pytest-asyncio` (dev-plan.md's own ruling on task 4.4 — inline-seeded tests only).
- Money/quantity fields keep their native Python types out of the DB layer (`sqlite3.Row` → `dict(row)`); never hand-roll JSON encoding of `sqlite3.Row` objects directly.

---

### Task 1: `ai/formatter.py`

**Files:**
- Create: `ai/formatter.py`
- Test: `tests/unit/test_formatter.py`

**Interfaces:**
- Produces: `build_payload(row: dict) -> dict`, `compute_hash(payload: dict) -> str` — consumed by Task 2 (n/a), Task 5 (`write_tools.store_thesis`), Task 8 (`digest._thesis_for`).

- [ ] **Step 1: Write the failing test**

```python
# tests/unit/test_formatter.py
"""Unit tests for ai/formatter.py."""
from ai import formatter


def _row(**overrides):
    row = {
        "ticker": "NVDA", "sector": "Technology", "sector_rank": 2,
        "above_50ma": 1, "above_200ma": 1, "ma_alignment": 1,
        "rsi": 62.34, "macd_signal": "bullish", "rs_vs_sector": 1.087,
        "ev_ebitda_ttm": 45.2, "revenue_growth_ttm": 0.62,
    }
    row.update(overrides)
    return row


def test_build_payload_shapes_and_rounds_fields():
    payload = formatter.build_payload(_row())
    assert payload == {
        "ticker": "NVDA", "sector": "Technology", "sector_rank": 2,
        "above_50ma": True, "above_200ma": True, "ma_alignment": True,
        "rsi": 62.3, "macd_signal": "bullish", "rs_vs_sector": 1.087,
        "ev_ebitda_ttm": 45.2, "revenue_growth_ttm": 0.62,
    }


def test_build_payload_handles_missing_optional_fields():
    payload = formatter.build_payload(_row(rsi=None, rs_vs_sector=None, ev_ebitda_ttm=None))
    assert payload["rsi"] is None
    assert payload["rs_vs_sector"] is None
    assert payload["ev_ebitda_ttm"] is None


def test_compute_hash_deterministic_regardless_of_field_order():
    payload_a = formatter.build_payload(_row())
    payload_b = dict(reversed(list(payload_a.items())))
    assert formatter.compute_hash(payload_a) == formatter.compute_hash(payload_b)


def test_compute_hash_changes_when_a_hashed_field_changes():
    base = formatter.compute_hash(formatter.build_payload(_row()))
    changed = formatter.compute_hash(formatter.build_payload(_row(rsi=70.0)))
    assert base != changed


def test_compute_hash_ignores_sector_field_per_adr06():
    """ADR-06's hash field list has sector_rank, not sector — sector is
    static classification metadata, not a signal; including it would bust
    the theses cache on a GICS reclassification with zero signal change."""
    base = formatter.compute_hash(formatter.build_payload(_row()))
    changed = formatter.compute_hash(formatter.build_payload(_row(sector="Financials")))
    assert base == changed
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_formatter.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ai.formatter'` (or `ImportError`)

- [ ] **Step 3: Write minimal implementation**

```python
# ai/formatter.py
"""
Converts a screener candidate row into the structured JSON payload used
for the on-demand thesis prompt (via MCP store_thesis) and the digest's
per-ticker signal table — and the SHA256 hash that keys the theses cache
(ADR-06).
"""
import hashlib
import json

# ADR-06's exact hash field list. Deliberately narrower than build_payload's
# output — "sector" is static classification metadata, not a signal, so
# it's excluded to avoid busting the cache on non-signal changes. Any new
# field added to the Claude thesis prompt must be added here too, or a
# stale thesis will be served after the underlying signals change.
_HASH_FIELDS = (
    "ticker", "above_50ma", "above_200ma", "ma_alignment", "rsi",
    "macd_signal", "rs_vs_sector", "sector_rank", "ev_ebitda_ttm",
    "revenue_growth_ttm",
)


def build_payload(row: dict) -> dict:
    return {
        "ticker": row["ticker"],
        "sector": row.get("sector"),
        "sector_rank": row.get("sector_rank"),
        "above_50ma": bool(row["above_50ma"]),
        "above_200ma": bool(row["above_200ma"]),
        "ma_alignment": bool(row["ma_alignment"]),
        "rsi": round(row["rsi"], 1) if row.get("rsi") is not None else None,
        "macd_signal": row.get("macd_signal"),
        "rs_vs_sector": round(row["rs_vs_sector"], 3) if row.get("rs_vs_sector") is not None else None,
        "ev_ebitda_ttm": row.get("ev_ebitda_ttm"),
        "revenue_growth_ttm": row.get("revenue_growth_ttm"),
    }


def compute_hash(payload: dict) -> str:
    hashed = {k: payload.get(k) for k in _HASH_FIELDS}
    canonical = json.dumps(hashed, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_formatter.py -v`
Expected: PASS (5 tests)

- [ ] **Step 5: Commit**

```bash
git add ai/formatter.py tests/unit/test_formatter.py
git commit -m "feat: add ai/formatter.py -- signal payload builder + ADR-06 cache hash"
```

---

### Task 2: `ai/thesis.py`

**Files:**
- Create: `ai/thesis.py`
- Test: `tests/unit/test_thesis.py`

**Interfaces:**
- Consumes: none (reads/writes `theses` table directly via `db.connection`)
- Produces: `check_cache(ticker: str, signal_hash: str) -> str | None`, `store(ticker: str, date: str, signal_hash: str, thesis_text: str) -> None`, `THESIS_SYSTEM_PROMPT: str` — consumed by Task 5 (`write_tools.store_thesis`), Task 8 (`digest._thesis_for`).

- [ ] **Step 1: Write the failing test**

```python
# tests/unit/test_thesis.py
"""Unit tests for ai/thesis.py — no Anthropic API calls (ADR-05): this
module is a pure cache layer over the theses table."""
from unittest.mock import patch

import config
from db import connection
from ai import thesis


def _seed_security(db_path, ticker="NVDA"):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES (?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker), db_path=db_path,
    )


def test_check_cache_returns_none_when_absent(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    with patch.object(config, "DB_PATH", db_path):
        assert thesis.check_cache("NVDA", "abc123") is None


def test_store_then_check_cache_returns_stored_text(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path)
    with patch.object(config, "DB_PATH", db_path):
        thesis.store("NVDA", "2026-09-01", "abc123", "Momentum is strong.")
        assert thesis.check_cache("NVDA", "abc123") == "Momentum is strong."


def test_store_is_idempotent_for_same_ticker_and_hash(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path)
    with patch.object(config, "DB_PATH", db_path):
        thesis.store("NVDA", "2026-09-01", "abc123", "First text.")
        thesis.store("NVDA", "2026-09-02", "abc123", "Second text.")
        rows = connection.fetchall(
            "SELECT * FROM theses WHERE ticker='NVDA' AND signal_hash='abc123'"
        )
    assert len(rows) == 1
    assert rows[0]["thesis_text"] == "Second text."


def test_check_cache_distinguishes_by_hash_not_just_ticker(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path)
    with patch.object(config, "DB_PATH", db_path):
        thesis.store("NVDA", "2026-09-01", "hash_a", "Thesis A.")
        assert thesis.check_cache("NVDA", "hash_b") is None
        assert thesis.check_cache("NVDA", "hash_a") == "Thesis A."


def test_thesis_system_prompt_is_a_nonempty_string():
    assert isinstance(thesis.THESIS_SYSTEM_PROMPT, str)
    assert len(thesis.THESIS_SYSTEM_PROMPT) > 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_thesis.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ai.thesis'`

- [ ] **Step 3: Write minimal implementation**

```python
# ai/thesis.py
"""
Thesis cache layer. No automated generation — ADR-05 superseded
tech-spec.md §12's async-Anthropic-API design. Theses are only ever
written when a human/Claude Code session calls MCP's store_thesis
(mcp_server/tools/write_tools.py); this module is the cache that call
goes through. THESIS_SYSTEM_PROMPT is retained only so a future Claude
Code skill can read it when composing a thesis — nothing here calls it.
"""
from db import connection

THESIS_SYSTEM_PROMPT = """You are a systematic equity research analyst. Given structured quantitative signals
for a stock, write exactly 3 sentences covering:
1. The technical trend and momentum rationale
2. The fundamental support for the idea
3. The key risk to the thesis

Be specific. Reference the actual signal values. Do not hedge excessively.
Output only the 3 sentences — no headers, no bullet points."""


def check_cache(ticker: str, signal_hash: str) -> str | None:
    row = connection.fetchone(
        "SELECT thesis_text FROM theses WHERE ticker = ? AND signal_hash = ?",
        (ticker, signal_hash),
    )
    return row["thesis_text"] if row else None


def store(ticker: str, date: str, signal_hash: str, thesis_text: str) -> None:
    connection.execute(
        """INSERT OR REPLACE INTO theses (ticker, date, signal_hash, thesis_text)
           VALUES (?, ?, ?, ?)""",
        (ticker, date, signal_hash, thesis_text),
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_thesis.py -v`
Expected: PASS (5 tests)

- [ ] **Step 5: Commit**

```bash
git add ai/thesis.py tests/unit/test_thesis.py
git commit -m "feat: add ai/thesis.py -- theses cache check/store, no automated generation (ADR-05)"
```

---

### Task 3: `db/connection.py` — `read_only` param on `fetchall`/`fetchone`

**Files:**
- Modify: `db/connection.py` (the `fetchall` and `fetchone` functions)
- Test: `tests/unit/test_connection.py` (append new tests to the existing file)

**Interfaces:**
- Produces: `fetchall(sql, params=(), db_path=None, read_only=False) -> list`, `fetchone(sql, params=(), db_path=None, read_only=False)` — consumed by Task 4 (`read_tools.py`, every handler).
- Note: `get_connection(db_path, read_only)` already supports this param today — `fetchall`/`fetchone` just never threaded it through. Backward compatible: default `read_only=False` unchanged for all ~100 existing call sites.

- [ ] **Step 1: Write the failing test**

Append to `tests/unit/test_connection.py` (existing file — add these functions at the end, don't touch what's already there):

```python
def test_fetchall_read_only_can_select(tmp_db):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('AAPL','Apple','equity',1,'2026-01-01','2026-01-01')",
        db_path=tmp_db,
    )
    rows = connection.fetchall("SELECT * FROM securities", db_path=tmp_db, read_only=True)
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAPL"


def test_fetchall_read_only_rejects_writes(tmp_db):
    with pytest.raises(sqlite3.OperationalError):
        connection.fetchall(
            "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
            "VALUES ('MSFT','Microsoft','equity',1,'2026-01-01','2026-01-01')",
            db_path=tmp_db, read_only=True,
        )


def test_fetchone_read_only_can_select(tmp_db):
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('GOOG','Alphabet','equity',1,'2026-01-01','2026-01-01')",
        db_path=tmp_db,
    )
    row = connection.fetchone(
        "SELECT * FROM securities WHERE ticker='GOOG'", db_path=tmp_db, read_only=True
    )
    assert row["name"] == "Alphabet"
```

(The file already imports `sqlite3` and `pytest` at the top and defines the `tmp_db` fixture — confirmed by reading the file; no new imports needed.)

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_connection.py -v -k read_only`
Expected: FAIL with `TypeError: fetchall() got an unexpected keyword argument 'read_only'`

- [ ] **Step 3: Write minimal implementation**

In `db/connection.py`, replace the existing `fetchall` and `fetchone` functions with:

```python
def fetchall(sql: str, params: tuple = (), db_path: str = None, read_only: bool = False) -> list:
    """SELECT returning all rows as sqlite3.Row objects (column access by name).
    read_only=True opens a read-only connection (ADR-08) — used by MCP read
    tool handlers so they can run concurrently with the pipeline's writes
    under WAL mode without holding a write lock."""
    conn = get_connection(db_path, read_only=read_only)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def fetchone(sql: str, params: tuple = (), db_path: str = None, read_only: bool = False):
    """SELECT returning first row or None. See fetchall's read_only note."""
    conn = get_connection(db_path, read_only=read_only)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_connection.py -v`
Expected: PASS (all existing tests plus the 3 new ones — confirms backward compatibility)

- [ ] **Step 5: Commit**

```bash
git add db/connection.py tests/unit/test_connection.py
git commit -m "feat: thread read_only through connection.fetchall/fetchone (ADR-08)"
```

---

### Task 4: `mcp_server/tools/read_tools.py`

**Files:**
- Create: `mcp_server/tools/read_tools.py`
- Test: `tests/unit/test_read_tools.py`

**Interfaces:**
- Consumes: `connection.fetchall(..., read_only=True)`, `connection.fetchone(..., read_only=True)` (Task 3)
- Produces: `get_macro_regime(as_of_date=None) -> dict`, `get_sector_rankings(as_of_date=None) -> list[dict]`, `get_screener_output(as_of_date=None, profile="growth_momentum") -> dict`, `get_signals(ticker, as_of_date=None) -> dict`, `get_financials(ticker) -> dict`, `get_prices(ticker, limit=252) -> list[dict]`, `get_active_recommendations() -> list[dict]`, `get_pipeline_health() -> dict` — all consumed by Task 6 (`server.py` registration), Task 5 (`write_tools._assemble_row`, indirectly via `get_signals`/`get_financials` pattern — actually Task 5 writes its own JOIN, see below), Task 7 (`snapshot.py`), Task 8 (`digest.py`).

- [ ] **Step 1: Write the failing test**

```python
# tests/unit/test_read_tools.py
"""Unit tests for mcp_server/tools/read_tools.py."""
import json
from unittest.mock import patch

import config
from db import connection
from mcp_server.tools import read_tools


def _seed_security(db_path, ticker, sector="Technology"):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker, sector), db_path=db_path,
    )


def test_get_macro_regime_returns_latest_row_on_or_before_date(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO macro_signals (date, regime, regime_score, factors_used) VALUES (?,?,?,?)",
        ("2026-08-31", "Risk-On", 4, 5), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO macro_signals (date, regime, regime_score, factors_used) VALUES (?,?,?,?)",
        ("2026-09-07", "Neutral", 3, 5), db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_macro_regime("2026-09-01")
    assert result["date"] == "2026-08-31"
    assert result["regime"] == "Risk-On"


def test_get_macro_regime_returns_empty_dict_when_no_data(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    with patch.object(config, "DB_PATH", db_path):
        assert read_tools.get_macro_regime("2026-09-01") == {}


def test_get_sector_rankings_returns_all_sectors_ordered_by_rank(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO sector_ranks (date, sector, rank) VALUES ('2026-09-01','Energy',3)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO sector_ranks (date, sector, rank) VALUES ('2026-09-01','Technology',1)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_sector_rankings("2026-09-01")
    assert [r["sector"] for r in result] == ["Technology", "Energy"]


def test_get_screener_output_reads_materialized_shortlist(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    shortlist = [{"ticker": "NVDA", "rank": 1}]
    connection.execute(
        "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) VALUES (?,?,?,?)",
        ("2026-09-01", "growth_momentum", json.dumps(shortlist), "2026-09-01T12:00:00Z"),
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_screener_output("2026-09-01", "growth_momentum")
    assert result["shortlist"] == shortlist
    assert result["computed_at"] == "2026-09-01T12:00:00Z"


def test_get_screener_output_returns_empty_shortlist_when_no_run_exists(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_screener_output("2026-09-01", "growth_momentum")
    assert result["shortlist"] == []
    assert result["computed_at"] is None


def test_get_signals_returns_latest_security_trend_row(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    connection.execute(
        "INSERT INTO security_trend (date, ticker, rsi) VALUES ('2026-09-01','NVDA',65.0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_signals("NVDA", "2026-09-05")
    assert result["rsi"] == 65.0


def test_get_financials_returns_latest_ttm_row(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date, revenue_growth_ttm) "
        "VALUES ('NVDA','TTM','ttm','2026-08-01',0.62)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_financials("NVDA")
    assert result["revenue_growth_ttm"] == 0.62


def test_get_prices_returns_most_recent_n_oldest_first(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    for d, close in [("2026-08-01", 100.0), ("2026-08-02", 101.0), ("2026-08-03", 102.0)]:
        connection.execute(
            "INSERT INTO prices (ticker, date, adj_close) VALUES ('NVDA',?,?)",
            (d, close), db_path=db_path,
        )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_prices("NVDA", limit=2)
    assert [r["date"] for r in result] == ["2026-08-02", "2026-08-03"]


def test_get_active_recommendations_excludes_closed_positions(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_security(db_path, "NVDA")
    _seed_security(db_path, "AMD")
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price, exit_date) "
        "VALUES ('NVDA','2026-08-01',100.0,NULL)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price, exit_date) "
        "VALUES ('AMD','2026-07-01',50.0,'2026-08-01')",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_active_recommendations()
    assert [r["ticker"] for r in result] == ["NVDA"]


def test_get_pipeline_health_returns_undelivered_alerts_and_recent_jobs(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-08-01','AMD','data_gap','old, already delivered',1)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO job_log (job_name, run_date, status, rows_processed, duration_ms) "
        "VALUES ('weekly','2026-09-01','success',500,12000)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        result = read_tools.get_pipeline_health()
    assert len(result["undelivered_alerts"]) == 1
    assert result["undelivered_alerts"][0]["ticker"] == "NVDA"
    assert len(result["recent_jobs"]) == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_read_tools.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mcp_server.tools.read_tools'`

- [ ] **Step 3: Write minimal implementation**

```python
# mcp_server/tools/read_tools.py
"""
Read-only MCP tool handlers (ADR-08). Every handler opens a read-only
SQLite connection via db.connection's read_only=True param — WAL mode
lets these run concurrently with the pipeline's writes.
"""
import json
from datetime import date as _date

from db import connection


def get_macro_regime(as_of_date: str = None) -> dict:
    """Latest macro_signals row on or before as_of_date (default: today)."""
    as_of_date = as_of_date or _date.today().isoformat()
    row = connection.fetchone(
        "SELECT * FROM macro_signals WHERE date <= ? ORDER BY date DESC LIMIT 1",
        (as_of_date,), read_only=True,
    )
    return dict(row) if row else {}


def get_sector_rankings(as_of_date: str = None) -> list[dict]:
    """All sector_ranks rows for the latest date on or before as_of_date."""
    as_of_date = as_of_date or _date.today().isoformat()
    rows = connection.fetchall(
        """SELECT * FROM sector_ranks
           WHERE date = (SELECT MAX(date) FROM sector_ranks WHERE date <= ?)
           ORDER BY rank""",
        (as_of_date,), read_only=True,
    )
    return [dict(r) for r in rows]


def get_screener_output(as_of_date: str = None, profile: str = "growth_momentum") -> dict:
    """Materialized screener_runs row: shortlist + computed_at. Never
    re-runs the screener — that's run_screener_now's job (write_tools.py)."""
    as_of_date = as_of_date or _date.today().isoformat()
    row = connection.fetchone(
        """SELECT * FROM screener_runs
           WHERE profile = ? AND run_date <= ?
           ORDER BY run_date DESC LIMIT 1""",
        (profile, as_of_date), read_only=True,
    )
    if not row:
        return {"profile": profile, "run_date": None, "shortlist": [], "computed_at": None}
    return {
        "profile": row["profile"],
        "run_date": row["run_date"],
        "shortlist": json.loads(row["shortlist_json"]),
        "computed_at": row["computed_at"],
    }


def get_signals(ticker: str, as_of_date: str = None) -> dict:
    """Latest security_trend row for ticker on or before as_of_date."""
    as_of_date = as_of_date or _date.today().isoformat()
    row = connection.fetchone(
        """SELECT * FROM security_trend WHERE ticker = ? AND date <= ?
           ORDER BY date DESC LIMIT 1""",
        (ticker, as_of_date), read_only=True,
    )
    return dict(row) if row else {}


def get_financials(ticker: str) -> dict:
    """Latest TTM financials row for ticker (financials retains one TTM
    row per ticker — no history, see screener.py's own known-limitation note)."""
    row = connection.fetchone(
        "SELECT * FROM financials WHERE ticker = ? AND period_type = 'ttm'",
        (ticker,), read_only=True,
    )
    return dict(row) if row else {}


def get_prices(ticker: str, limit: int = 252) -> list[dict]:
    """Most recent `limit` daily price rows for ticker, oldest first."""
    rows = connection.fetchall(
        "SELECT * FROM prices WHERE ticker = ? ORDER BY date DESC LIMIT ?",
        (ticker, limit), read_only=True,
    )
    return [dict(r) for r in reversed(rows)]


def get_active_recommendations() -> list[dict]:
    """Open recommendations (exit_date IS NULL). Empty until
    tracking/performance.py exists (Week 9-10) — that's expected, not a bug."""
    rows = connection.fetchall(
        "SELECT * FROM recommendations WHERE exit_date IS NULL ORDER BY entry_date DESC",
        read_only=True,
    )
    return [dict(r) for r in rows]


def get_pipeline_health() -> dict:
    """Undelivered alerts + last 7 job_log rows, per arch-design.md §4."""
    alerts = connection.fetchall(
        "SELECT * FROM alerts WHERE delivered = 0 ORDER BY date DESC",
        read_only=True,
    )
    jobs = connection.fetchall(
        "SELECT * FROM job_log ORDER BY id DESC LIMIT 7",
        read_only=True,
    )
    return {
        "undelivered_alerts": [dict(r) for r in alerts],
        "recent_jobs": [dict(r) for r in jobs],
    }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_read_tools.py -v`
Expected: PASS (10 tests)

- [ ] **Step 5: Commit**

```bash
git add mcp_server/tools/read_tools.py tests/unit/test_read_tools.py
git commit -m "feat: add mcp_server/tools/read_tools.py -- 8 read-only MCP tool handlers"
```

---

### Task 5: `mcp_server/tools/write_tools.py`

**Files:**
- Create: `mcp_server/tools/write_tools.py`
- Test: `tests/unit/test_write_tools.py`

**Interfaces:**
- Consumes: `formatter.build_payload`/`compute_hash` (Task 1), `thesis.check_cache`/`store` (Task 2), `read_tools.get_screener_output` (Task 4), `screener.run` (existing)
- Produces: `store_thesis(ticker, thesis_text, as_of_date=None) -> dict` (keys: `ticker`, `signal_hash`, `cached`, `thesis_text`), `run_screener_now(profile="growth_momentum", as_of_date=None) -> dict` — both consumed by Task 6 (`server.py`)

- [ ] **Step 1: Write the failing test**

```python
# tests/unit/test_write_tools.py
"""Unit tests for mcp_server/tools/write_tools.py."""
from unittest.mock import patch

import pytest

import config
from db import connection
from mcp_server.tools import write_tools


def _seed_signal_row(db_path, ticker="NVDA", sector="Technology", rsi=62.0, sector_rank=2):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker, sector), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO security_trend (date, ticker, above_50ma, above_200ma, ma_alignment, rsi, macd_signal, rs_vs_sector) "
        "VALUES ('2026-09-01', ?, 1, 1, 1, ?, 'bullish', 1.05)",
        (ticker, rsi), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO financials (ticker, period, period_type, report_date, ev_ebitda_ttm, revenue_growth_ttm) "
        "VALUES (?,'TTM','ttm','2026-08-01',45.2,0.62)",
        (ticker,), db_path=db_path,
    )
    connection.execute(
        "INSERT INTO sector_ranks (date, sector, rank) VALUES ('2026-09-01', ?, ?)",
        (sector, sector_rank), db_path=db_path,
    )


def test_store_thesis_writes_new_thesis_and_returns_cached_false(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_signal_row(db_path)
    with patch.object(config, "DB_PATH", db_path):
        result = write_tools.store_thesis("NVDA", "Strong momentum.", "2026-09-01")
    assert result["cached"] is False
    assert result["thesis_text"] == "Strong momentum."
    assert len(result["signal_hash"]) == 64  # sha256 hex digest length


def test_store_thesis_returns_cached_thesis_on_second_call_with_unchanged_signals(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_signal_row(db_path)
    with patch.object(config, "DB_PATH", db_path):
        first = write_tools.store_thesis("NVDA", "Strong momentum.", "2026-09-01")
        second = write_tools.store_thesis("NVDA", "A different thesis text.", "2026-09-01")
    assert second["cached"] is True
    assert second["thesis_text"] == "Strong momentum."
    assert second["signal_hash"] == first["signal_hash"]


def test_store_thesis_raises_when_ticker_has_no_signal_data(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('ORPHAN','Orphan Co','equity',1,'2026-01-01','2026-01-01')",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        with pytest.raises(ValueError):
            write_tools.store_thesis("ORPHAN", "Thesis text.", "2026-09-01")


def test_run_screener_now_calls_screener_and_returns_materialized_output(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    fake_shortlist = [{"ticker": "NVDA", "rank": 1}]
    with patch.object(config, "DB_PATH", db_path), \
         patch("mcp_server.tools.write_tools.screener.run", return_value=fake_shortlist) as mock_run:
        # screener.run() itself writes screener_runs (screener.py's
        # _write_screener_run) — simulate that side effect here since
        # screener.run is mocked out in this test.
        connection.execute(
            "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) "
            "VALUES ('2026-09-01','growth_momentum', ?, '2026-09-01T12:00:00Z')",
            ('[{"ticker": "NVDA", "rank": 1}]',), db_path=db_path,
        )
        result = write_tools.run_screener_now("growth_momentum", "2026-09-01")
    mock_run.assert_called_once_with("growth_momentum", "2026-09-01")
    assert result["shortlist"] == fake_shortlist
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_write_tools.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mcp_server.tools.write_tools'`

- [ ] **Step 3: Write minimal implementation**

```python
# mcp_server/tools/write_tools.py
"""
Write MCP tool handlers. store_thesis computes the signal hash
server-side (ADR-06/ADR-08 — never trusts a caller-supplied hash).
run_screener_now reuses the exact growth_momentum path jobs/weekly.py
already runs, on demand.
"""
from datetime import date as _date

from ai import formatter, thesis
from db import connection
from mcp_server.tools import read_tools
from screener import screener


def _assemble_row(ticker: str, as_of_date: str) -> dict | None:
    """One-ticker version of screener._candidate_rows's JOIN — assembles
    the same shape ai.formatter.build_payload() expects."""
    row = connection.fetchone(
        """SELECT
               s.ticker, s.sector,
               st.above_50ma, st.above_200ma, st.ma_alignment, st.rsi,
               st.macd_signal, st.rs_vs_sector,
               f.ev_ebitda_ttm, f.revenue_growth_ttm,
               sr.rank AS sector_rank
           FROM securities s
           LEFT JOIN security_trend st ON st.ticker = s.ticker
                AND st.date = (SELECT MAX(date) FROM security_trend WHERE ticker = s.ticker AND date <= ?)
           LEFT JOIN financials f ON f.ticker = s.ticker AND f.period_type = 'ttm'
           LEFT JOIN sector_ranks sr ON sr.sector = s.sector
                AND sr.date = (SELECT MAX(date) FROM sector_ranks WHERE date <= ?)
           WHERE s.ticker = ?""",
        (as_of_date, as_of_date, ticker), read_only=True,
    )
    if row is None or row["above_50ma"] is None:
        return None
    result = dict(row)
    for col in ("above_50ma", "above_200ma", "ma_alignment"):
        if result.get(col) is not None:
            result[col] = bool(result[col])
    return result


def store_thesis(ticker: str, thesis_text: str, as_of_date: str = None) -> dict:
    as_of_date = as_of_date or _date.today().isoformat()
    row = _assemble_row(ticker, as_of_date)
    if row is None:
        raise ValueError(
            f"No signal data for {ticker!r} as of {as_of_date} — "
            "has the pipeline run for this ticker?"
        )
    payload = formatter.build_payload(row)
    signal_hash = formatter.compute_hash(payload)
    cached = thesis.check_cache(ticker, signal_hash)
    if cached is not None:
        return {"ticker": ticker, "signal_hash": signal_hash, "cached": True, "thesis_text": cached}
    thesis.store(ticker, as_of_date, signal_hash, thesis_text)
    return {"ticker": ticker, "signal_hash": signal_hash, "cached": False, "thesis_text": thesis_text}


def run_screener_now(profile: str = "growth_momentum", as_of_date: str = None) -> dict:
    as_of_date = as_of_date or _date.today().isoformat()
    screener.run(profile, as_of_date)
    return read_tools.get_screener_output(as_of_date, profile)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_write_tools.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add mcp_server/tools/write_tools.py tests/unit/test_write_tools.py
git commit -m "feat: add mcp_server/tools/write_tools.py -- store_thesis + run_screener_now"
```

---

### Task 6: `mcp_server/server.py` + `.mcp.json` + `mcp_server/README.md`

**Files:**
- Create: `mcp_server/server.py`, `.mcp.json` (project root), `mcp_server/README.md`
- Test: `tests/integration/test_mcp_server.py`

**Interfaces:**
- Consumes: all 8 functions from Task 4, both functions from Task 5
- Produces: a running MCP server exposing exactly 10 tools by the names used in Tasks 4-5's function names

- [ ] **Step 1: Install the dependency and smoke-check the SDK's current API**

```bash
pip install mcp
python3 -c "from mcp.server import MCPServer; from mcp import Client; print('mcp SDK import OK')"
```

If this import fails, the installed `mcp` version has a different API than what Step 3 below uses (sourced from Context7's `/modelcontextprotocol/python-sdk` docs as of 2026-09-06 — this SDK has renamed its top-level server class before, per its own `docs/whats-new.md`). Check `python3 -c "import mcp; print(mcp.__version__)"` and adjust the import in Step 3 to match whatever that version's docs say (`from mcp.server.fastmcp import FastMCP` is the older v1 name for the same class) before proceeding.

- [ ] **Step 2: Write the failing test**

```python
# tests/integration/test_mcp_server.py
"""
Integration test — starts the real MCPServer in-process (no subprocess)
and drives it via an in-memory Client, verifying Claude Code's actual
discovery/call path. The underlying handler logic itself is already
covered by test_read_tools.py / test_write_tools.py; this file only
checks that server.py wires all 10 of them up correctly.
"""
import asyncio
from unittest.mock import patch

import config
from db import connection
from mcp import Client
from mcp_server.server import mcp

EXPECTED_TOOL_NAMES = {
    "get_macro_regime", "get_sector_rankings", "get_screener_output",
    "get_signals", "get_financials", "get_prices",
    "get_active_recommendations", "get_pipeline_health",
    "store_thesis", "run_screener_now",
}


def test_server_registers_all_ten_tools():
    async def _list():
        async with Client(mcp) as client:
            return await client.list_tools()

    result = asyncio.run(_list())
    names = {t.name for t in result.tools}
    assert names == EXPECTED_TOOL_NAMES


def test_get_pipeline_health_callable_through_the_protocol(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )

    async def _call():
        async with Client(mcp) as client:
            return await client.call_tool("get_pipeline_health", {})

    with patch.object(config, "DB_PATH", db_path):
        result = asyncio.run(_call())

    assert result.is_error is False
    assert result.structured_content["undelivered_alerts"][0]["ticker"] == "NVDA"
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pytest tests/integration/test_mcp_server.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'mcp_server.server'`

- [ ] **Step 4: Write minimal implementation**

```python
# mcp_server/server.py
"""
MCP server entry point — stdio transport (ADR-08). Registers all 8 read
tools + store_thesis + run_screener_now (10 total). Start with:
    python -m mcp_server.server
Claude Code auto-discovers it via the project's .mcp.json.
"""
from mcp.server import MCPServer

from mcp_server.tools import read_tools, write_tools

mcp = MCPServer("investing-tool")

for _fn in (
    read_tools.get_macro_regime,
    read_tools.get_sector_rankings,
    read_tools.get_screener_output,
    read_tools.get_signals,
    read_tools.get_financials,
    read_tools.get_prices,
    read_tools.get_active_recommendations,
    read_tools.get_pipeline_health,
    write_tools.store_thesis,
    write_tools.run_screener_now,
):
    mcp.add_tool(_fn)

if __name__ == "__main__":
    mcp.run()
```

```json
// .mcp.json (project root)
{
  "mcpServers": {
    "investing-tool": {
      "command": "python",
      "args": ["-m", "mcp_server.server"]
    }
  }
}
```

```markdown
<!-- mcp_server/README.md -->
# Investing-Tool MCP Server

Exposes 10 tools to Claude Code over stdio (ADR-08, arch-design.md §7).

## Start

Registered in the project's `.mcp.json` — Claude Code starts it
automatically per-session. To run it standalone for debugging:

    python -m mcp_server.server

## Tools

| Tool | Reads/Writes | Notes |
|------|-------------|-------|
| `get_macro_regime(as_of_date=None)` | `macro_signals` | Latest row on or before `as_of_date` |
| `get_sector_rankings(as_of_date=None)` | `sector_ranks` | All sectors, ordered by rank |
| `get_screener_output(as_of_date=None, profile="growth_momentum")` | `screener_runs` | Materialized shortlist, never re-runs the screener |
| `get_signals(ticker, as_of_date=None)` | `security_trend` | Latest row for ticker |
| `get_financials(ticker)` | `financials` | Latest TTM row |
| `get_prices(ticker, limit=252)` | `prices` | Most recent `limit` rows, oldest first |
| `get_active_recommendations()` | `recommendations` | Open positions (empty until Week 9-10's tracking/performance.py lands) |
| `get_pipeline_health()` | `alerts`, `job_log` | Undelivered alerts + last 7 job runs |
| `store_thesis(ticker, thesis_text, as_of_date=None)` | `theses` | Computes signal hash server-side; returns cached thesis if unchanged |
| `run_screener_now(profile="growth_momentum", as_of_date=None)` | `screener_runs` | On-demand screener refresh outside the weekly schedule |

If the server isn't running, these tools are simply unavailable to Claude
Code for that session — no error, no fallback (ADR-08 consequence).
```

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest tests/integration/test_mcp_server.py -v`
Expected: PASS (2 tests)

- [ ] **Step 6: Commit**

```bash
git add mcp_server/server.py .mcp.json mcp_server/README.md tests/integration/test_mcp_server.py
git commit -m "feat: add mcp_server/server.py -- registers all 10 MCP tools over stdio"
```

---

### Task 7: `reports/snapshot.py` + `reports/templates/snapshot.md.j2`

**Files:**
- Create: `reports/snapshot.py`, `reports/templates/snapshot.md.j2`
- Test: `tests/unit/test_snapshot.py`

**Interfaces:**
- Consumes: `read_tools.get_macro_regime`, `get_sector_rankings`, `get_screener_output`, `get_pipeline_health` (Task 4)
- Produces: `build_snapshot_data(as_of_date: str) -> dict`, `render(snapshot_data: dict, output_dir: str = None) -> str`, `get_past_ideas(as_of_date: str) -> list[dict]` (public — reused by Task 8) — consumed by Task 9 (`jobs/weekly.py`)

- [ ] **Step 1: Write the failing test**

```python
# tests/unit/test_snapshot.py
"""Unit tests for reports/snapshot.py."""
from pathlib import Path
from unittest.mock import patch

import config
from db import connection
from reports import snapshot


def test_build_snapshot_data_assembles_all_sections(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO macro_signals (date, regime, regime_score, factors_used) VALUES ('2026-09-01','Risk-On',4,5)",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        data = snapshot.build_snapshot_data("2026-09-01")
    assert data["macro"]["regime"] == "Risk-On"
    assert data["shortlist"] == []
    assert len(data["pipeline_health"]["undelivered_alerts"]) == 1


def test_get_past_ideas_finds_recommendations_entered_around_four_weeks_ago(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('NVDA','NVIDIA','equity',1,'2026-01-01','2026-01-01')",
        db_path=db_path,
    )
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price) VALUES ('NVDA','2026-08-04',120.0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        ideas = snapshot.get_past_ideas("2026-09-01")
    assert len(ideas) == 1
    assert ideas[0]["ticker"] == "NVDA"


def test_get_past_ideas_excludes_recent_and_stale_entries(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO securities (ticker, name, security_type, active, created_at, updated_at) "
        "VALUES ('AAPL','Apple','equity',1,'2026-01-01','2026-01-01')",
        db_path=db_path,
    )
    # entered 3 days ago -- too recent to be a "~4 weeks ago" past idea
    connection.execute(
        "INSERT INTO recommendations (ticker, entry_date, entry_price) VALUES ('AAPL','2026-08-29',200.0)",
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        ideas = snapshot.get_past_ideas("2026-09-01")
    assert ideas == []


def test_render_writes_markdown_file_and_marks_alerts_delivered(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = snapshot.build_snapshot_data("2026-09-01")
        path = snapshot.render(data, output_dir=str(output_dir))
        alert_row = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='NVDA'")
    assert path == str(output_dir / "2026-09-01-snapshot.md")
    assert Path(path).exists()
    assert "2026-09-01" in Path(path).read_text()
    assert alert_row["delivered"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_snapshot.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'reports.snapshot'`

- [ ] **Step 3: Write minimal implementation**

```python
# reports/snapshot.py
"""
Assembles the automated Monday snapshot (no AI theses — arch-design.md
§4 step 8) and renders it via Jinja2. Reuses
mcp_server/tools/read_tools.py's query functions directly (plain Python
imports — read_tools.py has no dependency on the `mcp` package, only
mcp_server/server.py does) instead of re-implementing the same SQL.
"""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

import config
from db import connection
from mcp_server.tools import read_tools

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_OUTPUT_DIR = config.BASE_DIR / "reports" / "output"


def get_past_ideas(as_of_date: str) -> list[dict]:
    """Recommendations entered 21-35 days before as_of_date (~4 weeks)."""
    rows = connection.fetchall(
        """SELECT * FROM recommendations
           WHERE entry_date <= date(?, '-21 days')
             AND entry_date >= date(?, '-35 days')
           ORDER BY entry_date DESC""",
        (as_of_date, as_of_date), read_only=True,
    )
    return [dict(r) for r in rows]


def build_snapshot_data(as_of_date: str) -> dict:
    screener_output = read_tools.get_screener_output(as_of_date)
    return {
        "date": as_of_date,
        "macro": read_tools.get_macro_regime(as_of_date),
        "sectors": read_tools.get_sector_rankings(as_of_date),
        "shortlist": screener_output["shortlist"],
        "screener_computed_at": screener_output["computed_at"],
        "past_ideas": get_past_ideas(as_of_date),
        "pipeline_health": read_tools.get_pipeline_health(),
    }


def render(snapshot_data: dict, output_dir: str = None) -> str:
    output_dir = Path(output_dir or _OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)
    env = Environment(loader=FileSystemLoader(str(_TEMPLATES_DIR)))
    template = env.get_template("snapshot.md.j2")
    rendered = template.render(**snapshot_data)
    path = output_dir / f"{snapshot_data['date']}-snapshot.md"
    path.write_text(rendered)
    _mark_alerts_delivered(snapshot_data["pipeline_health"]["undelivered_alerts"])
    return str(path)


def _mark_alerts_delivered(alerts: list[dict]) -> None:
    for alert in alerts:
        connection.execute("UPDATE alerts SET delivered = 1 WHERE id = ?", (alert["id"],))
```

```jinja
{# reports/templates/snapshot.md.j2 #}
# Weekly Snapshot — {{ date }}

## Macro Regime
{% if macro %}**{{ macro.regime }}** ({{ macro.regime_score }}/{{ macro.factors_used }} factors)
{% else %}_No macro data available for this date._
{% endif %}

## Sector Rotation
{% for s in sectors %}{{ loop.index }}. {{ s.sector }} (rank {{ s.rank }})
{% else %}_No sector data available for this date._
{% endfor %}

## Shortlist ({{ shortlist|length }} names){% if screener_computed_at %} — computed {{ screener_computed_at }}{% endif %}
{% for stock in shortlist %}
- **{{ stock.ticker }}** — {{ stock.sector }} (sector rank {{ stock.sector_rank }}, composite {{ stock.composite_score }})
  _AI thesis not generated for automated snapshots — ask Claude Code to generate one via MCP._
{% else %}
_No candidates passed the screener for this date._
{% endfor %}

## Past Ideas (~4 weeks ago)
{% for idea in past_ideas %}- {{ idea.ticker }}: entered {{ idea.entry_date }} @ {{ idea.entry_price }}, return {{ idea.return_pct }}
{% else %}_No tracked ideas from ~4 weeks ago yet._
{% endfor %}

## Pipeline Health
**Undelivered alerts:** {{ pipeline_health.undelivered_alerts|length }}
{% for a in pipeline_health.undelivered_alerts %}- [{{ a.alert_type }}] {{ a.ticker or 'pipeline' }}: {{ a.message }}
{% endfor %}
**Recent jobs:**
{% for j in pipeline_health.recent_jobs %}- {{ j.job_name }} ({{ j.run_date }}): {{ j.status }}, {{ j.rows_processed }} rows
{% endfor %}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_snapshot.py -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add reports/snapshot.py reports/templates/snapshot.md.j2 tests/unit/test_snapshot.py
git commit -m "feat: add reports/snapshot.py -- automated no-AI Monday snapshot"
```

---

### Task 8: `reports/digest.py` + `reports/templates/digest.md.j2` + `digest.html.j2`

**Files:**
- Create: `reports/digest.py`, `reports/templates/digest.md.j2`, `reports/templates/digest.html.j2`
- Test: `tests/unit/test_digest.py`

**Interfaces:**
- Consumes: `read_tools.*` (Task 4), `formatter.build_payload`/`compute_hash` (Task 1), `thesis.check_cache` (Task 2), `snapshot.get_past_ideas` (Task 7)
- Produces: `build_digest_data(as_of_date: str) -> dict`, `render(digest_data: dict, format: str, output_dir: str = None) -> str` — not consumed by any job in this plan (on-demand only, per Reconciliation note 7)

- [ ] **Step 1: Write the failing test**

```python
# tests/unit/test_digest.py
"""Unit tests for reports/digest.py."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

import config
from ai import formatter
from db import connection
from reports import digest


def _seed_shortlist(db_path, ticker="NVDA"):
    connection.execute(
        "INSERT INTO securities (ticker, name, sector, security_type, active, created_at, updated_at) "
        "VALUES (?,?,?,'equity',1,'2026-01-01','2026-01-01')",
        (ticker, ticker, "Technology"), db_path=db_path,
    )
    stock = {
        "ticker": ticker, "sector": "Technology", "sector_rank": 2,
        "above_50ma": True, "above_200ma": True, "ma_alignment": True,
        "rsi": 62.3, "macd_signal": "bullish", "rs_vs_sector": 1.05,
        "ev_ebitda_ttm": 45.2, "revenue_growth_ttm": 0.62, "composite_score": 0.8,
        "rank": 1,
    }
    connection.execute(
        "INSERT INTO screener_runs (run_date, profile, shortlist_json, computed_at) VALUES (?,?,?,?)",
        ("2026-09-01", "growth_momentum", json.dumps([stock]), "2026-09-01T12:00:00Z"),
        db_path=db_path,
    )
    return stock


def test_build_digest_data_shows_placeholder_when_no_thesis_cached(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
    assert data["shortlist"][0]["thesis_text"] == digest._NO_THESIS_YET


def test_build_digest_data_shows_cached_thesis_when_hash_matches(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    stock = _seed_shortlist(db_path)
    signal_hash = formatter.compute_hash(formatter.build_payload(stock))
    connection.execute(
        "INSERT INTO theses (ticker, date, signal_hash, thesis_text) VALUES (?,?,?,?)",
        ("NVDA", "2026-09-01", signal_hash, "Momentum is strong and broad-based."),
        db_path=db_path,
    )
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
    assert data["shortlist"][0]["thesis_text"] == "Momentum is strong and broad-based."


def test_build_digest_data_thesis_alerts_and_earnings_flag_are_empty_for_now(tmp_path):
    """tracking/thesis_integrity.py and tracking/earnings_calendar.py don't
    exist yet (Week 9-10) -- these keys must exist and be empty, not
    missing or crashing."""
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
    assert data["thesis_alerts"] == []
    assert data["shortlist"][0]["earnings_flag"] is None


def test_render_rejects_pdf_format():
    with pytest.raises(ValueError, match="pdf"):
        digest.render({"date": "2026-09-01"}, format="pdf")


def test_render_markdown_writes_file_and_marks_alerts_delivered(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
        path = digest.render(data, format="markdown", output_dir=str(output_dir))
        alert_row = connection.fetchone("SELECT delivered FROM alerts WHERE ticker='NVDA'")
    assert path == str(output_dir / "2026-09-01.md")
    assert "NVDA" in Path(path).read_text()
    assert alert_row["delivered"] == 1


def test_render_html_writes_self_contained_file(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    _seed_shortlist(db_path)
    output_dir = tmp_path / "output"
    with patch.object(config, "DB_PATH", db_path):
        data = digest.build_digest_data("2026-09-01")
        path = digest.render(data, format="html", output_dir=str(output_dir))
    content = Path(path).read_text()
    assert path == str(output_dir / "2026-09-01.html")
    assert "<html>" in content
    assert "NVDA" in content
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_digest.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'reports.digest'`

- [ ] **Step 3: Write minimal implementation**

```python
# reports/digest.py
"""
Assembles the full on-demand digest (MD/HTML) — same underlying data as
snapshot.py, plus cached AI theses looked up by current signal hash
(ADR-05: digest never generates a thesis itself, only displays what's
already cached via MCP's store_thesis). thesis_alerts and per-ticker
earnings_flag are always empty for now -- tracking/thesis_integrity.py
and tracking/earnings_calendar.py don't exist yet (dev-plan.md Week
9-10); build_digest_data degrades gracefully rather than failing, so
this module needs no changes once those modules land -- they'll
populate the same keys this already returns.
"""
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

import config
from ai import formatter, thesis
from db import connection
from mcp_server.tools import read_tools
from reports import snapshot

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_OUTPUT_DIR = config.BASE_DIR / "reports" / "output"

_NO_THESIS_YET = "[No thesis yet — ask Claude Code to generate one for this ticker.]"


def _thesis_for(stock: dict) -> str:
    payload = formatter.build_payload(stock)
    signal_hash = formatter.compute_hash(payload)
    cached = thesis.check_cache(stock["ticker"], signal_hash)
    return cached if cached is not None else _NO_THESIS_YET


def build_digest_data(as_of_date: str) -> dict:
    screener_output = read_tools.get_screener_output(as_of_date)
    shortlist = []
    for stock in screener_output["shortlist"]:
        enriched = dict(stock)
        enriched["thesis_text"] = _thesis_for(stock)
        enriched["earnings_flag"] = None  # tracking/earnings_calendar.py: Week 9-10
        shortlist.append(enriched)

    return {
        "date": as_of_date,
        "macro": read_tools.get_macro_regime(as_of_date),
        "sectors": read_tools.get_sector_rankings(as_of_date),
        "shortlist": shortlist,
        "screener_computed_at": screener_output["computed_at"],
        "past_ideas": snapshot.get_past_ideas(as_of_date),
        "thesis_alerts": [],  # tracking/thesis_integrity.py: Week 9-10
        "pipeline_health": read_tools.get_pipeline_health(),
    }


def render(digest_data: dict, format: str, output_dir: str = None) -> str:
    if format not in ("markdown", "html"):
        raise ValueError(
            f"Unsupported format {format!r} — 'pdf' is deferred (weasyprint "
            "not installed; needs libpango/libcairo system libs, see ADR-04)"
        )
    output_dir = Path(output_dir or _OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)
    env = Environment(loader=FileSystemLoader(str(_TEMPLATES_DIR)))
    template_name = "digest.md.j2" if format == "markdown" else "digest.html.j2"
    ext = "md" if format == "markdown" else "html"
    template = env.get_template(template_name)
    rendered = template.render(**digest_data)
    path = output_dir / f"{digest_data['date']}.{ext}"
    path.write_text(rendered)
    _mark_alerts_delivered(digest_data["pipeline_health"]["undelivered_alerts"])
    return str(path)


def _mark_alerts_delivered(alerts: list[dict]) -> None:
    for alert in alerts:
        connection.execute("UPDATE alerts SET delivered = 1 WHERE id = ?", (alert["id"],))
```

```jinja
{# reports/templates/digest.md.j2 #}
# Weekly Research Digest — {{ date }}

## Macro Regime
{% if macro %}**{{ macro.regime }}** ({{ macro.regime_score }}/{{ macro.factors_used }} factors)
| Factor | Value |
|---|---|
| VIX | {{ macro.vix }} |
| Yield curve (10Y-2Y) | {{ macro.yield_curve }} |
| Breadth | {{ macro.breadth_pct }}% |
{% else %}_No macro data available for this date._
{% endif %}

## Sector Rotation
{% for s in sectors %}{{ loop.index }}. {{ s.sector }} — composite {{ s.composite_score }} (rank change {{ s.rank_change }})
{% else %}_No sector data available for this date._
{% endfor %}

## Shortlist ({{ shortlist|length }} names){% if screener_computed_at %} — computed {{ screener_computed_at }}{% endif %}
{% for stock in shortlist %}
### {{ stock.ticker }} — {{ stock.sector }} (Sector rank: {{ stock.sector_rank }})
| Signal | Value |
|---|---|
| Above 50MA / 200MA | {{ stock.above_50ma }} / {{ stock.above_200ma }} |
| RSI | {{ stock.rsi }} |
| MACD | {{ stock.macd_signal }} |
| RS vs sector | {{ stock.rs_vs_sector }} |
| EV/EBITDA (TTM) | {{ stock.ev_ebitda_ttm }} |
| Revenue growth (TTM) | {{ stock.revenue_growth_ttm }} |

{{ stock.thesis_text }}
{% if stock.earnings_flag %}⚠️ {{ stock.earnings_flag }}{% endif %}
{% else %}
_No candidates passed the screener for this date._
{% endfor %}

## Past Ideas (~4 weeks ago)
{% for idea in past_ideas %}- {{ idea.ticker }}: entered {{ idea.entry_date }} @ {{ idea.entry_price }} — return {{ idea.return_pct }} (SPY: {{ idea.spy_return_pct }})
{% else %}_No tracked ideas from ~4 weeks ago yet._
{% endfor %}

## Thesis Alerts
{% for alert in thesis_alerts %}- {{ alert.ticker }}: {{ alert.condition }} ({{ alert.actual }} vs threshold {{ alert.threshold }})
{% else %}_No thesis integrity alerts._
{% endfor %}

## Pipeline Health
**Undelivered alerts:** {{ pipeline_health.undelivered_alerts|length }}
{% for a in pipeline_health.undelivered_alerts %}- [{{ a.alert_type }}] {{ a.ticker or 'pipeline' }}: {{ a.message }}
{% endfor %}
**Recent jobs:**
{% for j in pipeline_health.recent_jobs %}- {{ j.job_name }} ({{ j.run_date }}): {{ j.status }}, {{ j.rows_processed }} rows
{% endfor %}
```

```jinja
{# reports/templates/digest.html.j2 -- self-contained, inline CSS #}
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Weekly Research Digest — {{ date }}</title>
<style>
  body { font-family: -apple-system, Helvetica, Arial, sans-serif; max-width: 900px; margin: 2rem auto; color: #1a1a1a; }
  h1, h2, h3 { color: #0f172a; }
  table { border-collapse: collapse; width: 100%; margin: 0.5rem 0 1rem; }
  th, td { border: 1px solid #e2e8f0; padding: 4px 8px; text-align: left; font-size: 0.9rem; }
  .stock { border: 1px solid #e2e8f0; border-radius: 6px; padding: 1rem; margin-bottom: 1rem; }
  .muted { color: #64748b; font-style: italic; }
  .alert { color: #b91c1c; }
</style>
</head>
<body>
<h1>Weekly Research Digest — {{ date }}</h1>

<h2>Macro Regime</h2>
{% if macro %}<p><strong>{{ macro.regime }}</strong> ({{ macro.regime_score }}/{{ macro.factors_used }} factors)</p>
<table><tr><th>Factor</th><th>Value</th></tr>
<tr><td>VIX</td><td>{{ macro.vix }}</td></tr>
<tr><td>Yield curve (10Y-2Y)</td><td>{{ macro.yield_curve }}</td></tr>
<tr><td>Breadth</td><td>{{ macro.breadth_pct }}%</td></tr>
</table>
{% else %}<p class="muted">No macro data available for this date.</p>{% endif %}

<h2>Sector Rotation</h2>
<ol>
{% for s in sectors %}<li>{{ s.sector }} — composite {{ s.composite_score }} (rank change {{ s.rank_change }})</li>
{% else %}<li class="muted">No sector data available for this date.</li>{% endfor %}
</ol>

<h2>Shortlist ({{ shortlist|length }} names){% if screener_computed_at %} — computed {{ screener_computed_at }}{% endif %}</h2>
{% for stock in shortlist %}
<div class="stock">
<h3>{{ stock.ticker }} — {{ stock.sector }} (Sector rank: {{ stock.sector_rank }})</h3>
<table><tr><th>Signal</th><th>Value</th></tr>
<tr><td>Above 50MA / 200MA</td><td>{{ stock.above_50ma }} / {{ stock.above_200ma }}</td></tr>
<tr><td>RSI</td><td>{{ stock.rsi }}</td></tr>
<tr><td>MACD</td><td>{{ stock.macd_signal }}</td></tr>
<tr><td>RS vs sector</td><td>{{ stock.rs_vs_sector }}</td></tr>
<tr><td>EV/EBITDA (TTM)</td><td>{{ stock.ev_ebitda_ttm }}</td></tr>
<tr><td>Revenue growth (TTM)</td><td>{{ stock.revenue_growth_ttm }}</td></tr>
</table>
<p>{{ stock.thesis_text }}</p>
{% if stock.earnings_flag %}<p class="alert">⚠️ {{ stock.earnings_flag }}</p>{% endif %}
</div>
{% else %}<p class="muted">No candidates passed the screener for this date.</p>{% endfor %}

<h2>Past Ideas (~4 weeks ago)</h2>
<ul>
{% for idea in past_ideas %}<li>{{ idea.ticker }}: entered {{ idea.entry_date }} @ {{ idea.entry_price }} — return {{ idea.return_pct }} (SPY: {{ idea.spy_return_pct }})</li>
{% else %}<li class="muted">No tracked ideas from ~4 weeks ago yet.</li>{% endfor %}
</ul>

<h2>Thesis Alerts</h2>
<ul>
{% for alert in thesis_alerts %}<li>{{ alert.ticker }}: {{ alert.condition }} ({{ alert.actual }} vs threshold {{ alert.threshold }})</li>
{% else %}<li class="muted">No thesis integrity alerts.</li>{% endfor %}
</ul>

<h2>Pipeline Health</h2>
<p>Undelivered alerts: {{ pipeline_health.undelivered_alerts|length }}</p>
<ul>
{% for a in pipeline_health.undelivered_alerts %}<li>[{{ a.alert_type }}] {{ a.ticker or 'pipeline' }}: {{ a.message }}</li>{% endfor %}
</ul>
<p>Recent jobs:</p>
<ul>
{% for j in pipeline_health.recent_jobs %}<li>{{ j.job_name }} ({{ j.run_date }}): {{ j.status }}, {{ j.rows_processed }} rows</li>{% endfor %}
</ul>
</body>
</html>
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_digest.py -v`
Expected: PASS (6 tests)

- [ ] **Step 5: Commit**

```bash
git add reports/digest.py reports/templates/digest.md.j2 reports/templates/digest.html.j2 tests/unit/test_digest.py
git commit -m "feat: add reports/digest.py -- on-demand MD/HTML digest with cached AI theses"
```

---

### Task 9: Wire `reports/snapshot.py` into `jobs/weekly.py`

**Files:**
- Modify: `jobs/weekly.py` (docstring + new step 5 + import)
- Modify: `tests/unit/test_weekly.py` (full rewrite — every existing `rows_processed` assertion shifts by the new step)

**Interfaces:**
- Consumes: `snapshot.build_snapshot_data`, `snapshot.render` (Task 7)

- [ ] **Step 1: Write the failing test — replace the entire contents of `tests/unit/test_weekly.py`**

```python
# tests/unit/test_weekly.py
"""
Unit tests for jobs/weekly.py. All five steps (sector_rotation,
macro_regime, screener, options_ingestion, snapshot) are mocked — this
file tests weekly.py's own orchestration (call order/args, job_status
accumulation, job_log write), not the underlying signal/screener/
ingestion/snapshot logic, which has its own test suites.

jobs.weekly.date is also patched in every test so options_ingestion's
today-vs-as_of_date skip check (it has no historical-chain capability) is
driven by a controlled "wall clock" value, not whatever day the test suite
actually runs on.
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


AS_OF = "2026-08-31"


def _mocked_run(as_of_date=AS_OF, sector_side_effect=None, macro_side_effect=None,
                 screener_side_effect=None, options_side_effect=None, options_failed=None,
                 options_tickers_processed=1, snapshot_side_effect=None, wall_clock_date=None):
    """Runs jobs.weekly.run(as_of_date) with all five dependencies mocked, plus
    jobs.weekly.date.today() pinned to wall_clock_date (default: as_of_date,
    i.e. "this is a live, non-backfill run" — the common case). Returns the
    five dependency mocks for call-assertion."""
    import jobs.weekly as weekly

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener, \
         patch("jobs.weekly.options_ingestion") as mock_options, \
         patch("jobs.weekly.snapshot") as mock_snapshot, \
         patch("jobs.weekly.date") as mock_date:
        mock_date.today.return_value.isoformat.return_value = wall_clock_date or as_of_date

        if sector_side_effect:
            mock_sector.compute.side_effect = sector_side_effect
        else:
            mock_sector.compute.return_value = [{"sector": "Technology", "rank": 1}]

        if macro_side_effect:
            mock_macro.compute.side_effect = macro_side_effect
        else:
            mock_macro.compute.return_value = {"regime_score": 4, "factors_used": 5, "regime": "Risk-On"}

        if screener_side_effect:
            mock_screener.run.side_effect = screener_side_effect
        else:
            mock_screener.run.return_value = [{"ticker": "AAA", "rank": 1}]

        if options_side_effect:
            mock_options.refresh.side_effect = options_side_effect
        else:
            mock_options.refresh.return_value = {
                "tickers_processed": options_tickers_processed, "contracts_loaded": 5,
                "failed": options_failed or [],
            }

        if snapshot_side_effect:
            mock_snapshot.build_snapshot_data.side_effect = snapshot_side_effect
        else:
            mock_snapshot.build_snapshot_data.return_value = {"date": as_of_date}
            mock_snapshot.render.return_value = f"/fake/reports/output/{as_of_date}-snapshot.md"

        weekly.run(as_of_date=as_of_date)

    return mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot


def test_run_calls_all_five_steps_with_as_of_date(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run()

    mock_sector.compute.assert_called_once_with(AS_OF)
    mock_macro.compute.assert_called_once_with(AS_OF)
    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)
    mock_snapshot.build_snapshot_data.assert_called_once_with(AS_OF)
    mock_snapshot.render.assert_called_once_with(mock_snapshot.build_snapshot_data.return_value)


def test_run_logs_success_and_sums_rows_processed(tmp_db):
    _mocked_run()

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "success"
    # 1 sector row + 1 macro row + 1 shortlisted ticker + 1 options ticker
    # processed + 1 snapshot written (flat 1, same convention as macro)
    assert row["rows_processed"] == 5
    assert row["error_message"] is None


def test_run_marks_partial_when_sector_rotation_fails(tmp_db):
    _mocked_run(sector_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # macro (1) + screener (1) + options (1) + snapshot (1) still counted; sector contributed 0
    assert row["rows_processed"] == 4
    assert "sector_rotation" in row["error_message"]


def test_run_marks_partial_when_sector_rotation_returns_empty(tmp_db):
    """An empty (not exception) result from sector_rotation.compute() means
    sector_ranks didn't actually get refreshed — must not read as success."""
    import jobs.weekly as weekly

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener, \
         patch("jobs.weekly.options_ingestion") as mock_options, \
         patch("jobs.weekly.snapshot") as mock_snapshot, \
         patch("jobs.weekly.date") as mock_date:
        mock_date.today.return_value.isoformat.return_value = AS_OF
        mock_sector.compute.return_value = []
        mock_macro.compute.return_value = {"regime_score": 4, "factors_used": 5, "regime": "Risk-On"}
        mock_screener.run.return_value = [{"ticker": "AAA", "rank": 1}]
        mock_options.refresh.return_value = {"tickers_processed": 1, "contracts_loaded": 5, "failed": []}
        mock_snapshot.build_snapshot_data.return_value = {"date": AS_OF}
        mock_snapshot.render.return_value = f"/fake/reports/output/{AS_OF}-snapshot.md"

        weekly.run(as_of_date=AS_OF)

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 4
    assert "sector_rotation" in row["error_message"]


def test_run_continues_to_macro_and_screener_when_sector_rotation_fails(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        sector_side_effect=Exception("boom")
    )

    mock_macro.compute.assert_called_once_with(AS_OF)
    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)
    mock_snapshot.render.assert_called_once()


def test_run_marks_partial_when_macro_regime_fails(tmp_db):
    _mocked_run(macro_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + screener (1) + options (1) + snapshot (1) still counted; macro contributed 0
    assert row["rows_processed"] == 4
    assert "macro_regime" in row["error_message"]


def test_run_continues_to_screener_when_macro_regime_fails(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        macro_side_effect=Exception("boom")
    )

    mock_screener.run.assert_called_once_with("growth_momentum", AS_OF)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)


def test_run_marks_partial_when_screener_fails(tmp_db):
    _mocked_run(screener_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + macro (1) + options (1) + snapshot (1) still counted; screener contributed 0
    assert row["rows_processed"] == 4
    assert "screener" in row["error_message"]


def test_run_continues_to_options_when_screener_fails(tmp_db):
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        screener_side_effect=Exception("boom")
    )

    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)


def test_run_marks_partial_when_options_ingestion_fails(tmp_db):
    _mocked_run(options_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + macro (1) + screener (1) + snapshot (1) still counted; options contributed 0
    assert row["rows_processed"] == 4
    assert "options_ingestion" in row["error_message"]


def test_run_marks_partial_when_some_options_tickers_fail(tmp_db):
    """A non-empty failed[] list from options_ingestion.refresh() is not an
    exception, but some tickers didn't actually get refreshed — must not
    read as silent success. Also verifies the exact failed-ticker count
    appears in error_message, not just the substring "options_ingestion"."""
    _mocked_run(options_failed=["AAPL", "MSFT"])

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 5
    assert "options_ingestion: 2 tickers failed" in row["error_message"]


def test_run_marks_partial_when_options_ingestion_processes_zero_tickers(tmp_db):
    """tickers_processed == 0 with no exception and no failed[] entries (e.g.
    an empty universe) must not read as silent success either."""
    _mocked_run(options_tickers_processed=0)

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 4
    assert "options_ingestion" in row["error_message"]


def test_run_marks_partial_when_snapshot_fails(tmp_db):
    _mocked_run(snapshot_side_effect=Exception("boom"))

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    # sector (1) + macro (1) + screener (1) + options (1) still counted; snapshot contributed 0
    assert row["rows_processed"] == 4
    assert "snapshot" in row["error_message"]


def test_run_writes_job_log_when_all_five_steps_fail(tmp_db):
    _mocked_run(
        sector_side_effect=Exception("a"),
        macro_side_effect=Exception("b"),
        screener_side_effect=Exception("c"),
        options_side_effect=Exception("d"),
        snapshot_side_effect=Exception("e"),
    )

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    assert row["status"] == "partial"
    assert row["rows_processed"] == 0
    assert "sector_rotation" in row["error_message"]
    assert "macro_regime" in row["error_message"]
    assert "screener" in row["error_message"]
    assert "options_ingestion" in row["error_message"]
    assert "snapshot" in row["error_message"]


def test_run_uses_todays_date_when_as_of_date_omitted(tmp_db):
    import jobs.weekly as weekly
    from datetime import date

    with patch("jobs.weekly.sector_rotation") as mock_sector, \
         patch("jobs.weekly.macro_regime") as mock_macro, \
         patch("jobs.weekly.screener") as mock_screener, \
         patch("jobs.weekly.options_ingestion") as mock_options, \
         patch("jobs.weekly.snapshot") as mock_snapshot:
        mock_sector.compute.return_value = []
        mock_macro.compute.return_value = {"regime_score": 0, "factors_used": 0, "regime": "Neutral"}
        mock_screener.run.return_value = []
        mock_options.refresh.return_value = {"tickers_processed": 0, "contracts_loaded": 0, "failed": []}
        mock_snapshot.build_snapshot_data.return_value = {"date": "irrelevant"}
        mock_snapshot.render.return_value = "/fake/path.md"

        weekly.run()

    today = date.today().isoformat()
    mock_sector.compute.assert_called_once_with(today)
    mock_macro.compute.assert_called_once_with(today)
    mock_screener.run.assert_called_once_with("growth_momentum", today)
    mock_options.refresh.assert_called_once_with(universe="sp500", max_days_out=30)
    mock_snapshot.build_snapshot_data.assert_called_once_with(today)


def test_run_skips_options_ingestion_when_as_of_date_is_not_today(tmp_db):
    """options_ingestion has no historical-chain capability (yfinance is
    live-quote only) — a --date backfill/test run must skip it rather than
    silently write today's live data under a job_log row tagged with a
    different date. Snapshot still runs regardless (it's independent)."""
    mock_sector, mock_macro, mock_screener, mock_options, mock_snapshot = _mocked_run(
        as_of_date="2026-07-01", wall_clock_date=AS_OF,
    )

    mock_options.refresh.assert_not_called()
    mock_snapshot.render.assert_called_once()

    row = connection.fetchone(
        "SELECT status, rows_processed, error_message FROM job_log WHERE job_name='weekly' ORDER BY id DESC LIMIT 1",
        db_path=tmp_db,
    )
    # skipping options is not a failure — sector/macro/screener/snapshot all succeeded
    assert row["status"] == "success"
    assert row["rows_processed"] == 4
    assert row["error_message"] is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_weekly.py -v`
Expected: FAIL — `AttributeError` (no `snapshot` attribute on `jobs.weekly` to patch) and/or wrong `rows_processed` values, since `jobs/weekly.py` hasn't been modified yet

- [ ] **Step 3: Modify `jobs/weekly.py`**

Add the import (alongside the existing `from screener import screener` line):

```python
from reports import snapshot
```

Update the module docstring's numbered list and trailing paragraph — replace:

```
4. Options chain snapshot (data/options_ingestion.py) — sp500 universe,
   ...
   long-running nightly run.

Per ADR-33 (dev/arch-design.md §17.1): fred_ingestion.fetch_latest() is
intentionally NOT called here — jobs/nightly.py already refreshes fred_data
every weekday night (ADR-31), so it's guaranteed fresh before this job runs
Monday morning. tech-spec.md §18's steps 4-6 (AI theses, tracking, digest)
are not wired here either — ai/thesis.py, tracking/performance.py,
tracking/thesis_integrity.py, and reports/digest.py don't exist yet; this
job will need a follow-up edit once they're built, the same incremental-
wiring pattern jobs/nightly.py has already gone through across every phase
this project has shipped.
```

with:

```
4. Options chain snapshot (data/options_ingestion.py) — sp500 universe,
   ...
   long-running nightly run.
5. Automated snapshot (reports/snapshot.py) — no AI theses (arch-design.md
   §4 step 8). Independent of step 4 — a snapshot failure shouldn't block
   options data from having been refreshed, and vice versa. Marks this
   week's alerts delivered=1.

Per ADR-33 (dev/arch-design.md §17.1): fred_ingestion.fetch_latest() is
intentionally NOT called here — jobs/nightly.py already refreshes fred_data
every weekday night (ADR-31), so it's guaranteed fresh before this job runs
Monday morning. ai/thesis.py and mcp_server/ now exist but are
interactive-only (ADR-05/ADR-08) — nothing for weekly.py to call.
tracking/performance.py, tracking/thesis_integrity.py, and
tracking/earnings_calendar.py still don't exist (dev-plan.md Week 9-10);
this job will need a follow-up edit once they're built, the same
incremental-wiring pattern jobs/nightly.py has already gone through across
every phase this project has shipped. reports/digest.py exists but is
on-demand only per arch-design.md's module responsibility table — it is
never called from here.
```

Add the new step, right after the options-ingestion `if/else` block and before `error_message = "; ".join(errors) if errors else None`:

```python
    # 5. Automated snapshot — no AI theses (arch-design.md §4 step 8).
    #    Independent of step 4 (options): a snapshot failure shouldn't
    #    block options data from having been refreshed, and vice versa.
    #    Counts as a flat 1 in rows_processed, same convention macro uses
    #    (one entity: the snapshot file itself).
    try:
        snapshot_data = snapshot.build_snapshot_data(today)
        snapshot_path = snapshot.render(snapshot_data)
        rows_processed += 1
        logger.info("Snapshot written: %s", snapshot_path)
    except Exception as exc:
        job_status = "partial"
        errors.append(f"snapshot: {exc}")
        logger.exception("snapshot.render failed: %s", exc)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_weekly.py -v`
Expected: PASS (16 tests)

- [ ] **Step 5: Run the full test suite to confirm no regressions**

Run: `pytest tests/ -v`
Expected: PASS (all tests, including every task in this plan plus every pre-existing test)

- [ ] **Step 6: Commit**

```bash
git add jobs/weekly.py tests/unit/test_weekly.py
git commit -m "feat: wire reports/snapshot.py into jobs/weekly.py as step 5"
```

---

## Self-Review

**Spec coverage:** dev-plan.md Week 6 tasks 6.1-6.7 → Tasks 1, 2, 4, 5, 6 above (6.8/6.9's fixture-DB/cache-behavior integration tests are folded into Tasks 5/6's unit+integration tests rather than kept as separate files — same coverage, no CSV fixtures per this codebase's established convention). Week 7 tasks 7.1-7.4 → Tasks 7, 8. Task 7.7 (schema) was already done (screener_runs exists). Task 7.5 (weekly.py orchestration) → Task 9. Tasks 7.8/7.9 (full e2e fixture pipeline test, regression snapshot test) are **not** in this plan — flagged as a deliberate, smaller follow-up once this lands, not a gap in scope: every module here already has unit+integration coverage, and an e2e fixture suite is additive polish, not required to make the pipeline produce readable output.

**Placeholder scan:** none found — every step has real, runnable code.

**Type consistency:** `signal_hash: str` and `thesis_text: str` are consistent from `ai/thesis.py` through `write_tools.store_thesis` and `reports/digest.py`. `shortlist: list[dict]` shape (`ticker`, `sector`, `sector_rank`, `above_50ma`, `above_200ma`, `ma_alignment`, `rsi`, `macd_signal`, `rs_vs_sector`, `ev_ebitda_ttm`, `revenue_growth_ttm`, `composite_score`, `rank`) is consistent from `screener.run()`'s existing output through `read_tools.get_screener_output`, `snapshot.build_snapshot_data`, and `digest.build_digest_data`.
