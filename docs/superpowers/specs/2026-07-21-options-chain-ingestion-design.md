# Options Chain Ingestion — Design

**Date:** 2026-07-21
**Status:** Approved (pending spec review)

## Problem

Options-based screening (e.g. "which short-dated calls look best given the sector-rotation
signal") currently requires live, ad hoc `yfinance` calls against individual tickers during a
conversation. There's no stored options data, and no way to screen the option chain for the
S&P 500 as a whole without hitting yfinance hundreds of times per question.

## Goal

Add a refreshable snapshot of near-term options chains for the S&P 500 universe to the
database, so screening/recommendation work can query stored data instead of live API calls.

## Non-goals

- Historical/time-series options data (IV history, backfilled chains). This is a
  point-in-time snapshot only, overwritten on each refresh.
- Automatic/nightly refresh. This is a manually-triggered function for now — see
  "Trigger" below.
- Coverage of Russell 1000/3000 or any universe beyond `sp500`. Can be extended later by
  passing a different `universe` argument; no design changes needed.

## Data model

New table in `db/schema.sql`, in the PRICE DATA section (options are priced data, same
tier as `prices`):

```sql
CREATE TABLE IF NOT EXISTS options_chains (
    ticker              TEXT NOT NULL REFERENCES securities(ticker),
    expiration          TEXT NOT NULL,   -- YYYY-MM-DD
    option_type         TEXT NOT NULL,   -- call / put
    strike              REAL NOT NULL,
    last_price          REAL,
    bid                 REAL,
    ask                 REAL,
    volume              INTEGER,
    open_interest       INTEGER,
    implied_volatility  REAL,
    in_the_money        INTEGER,         -- 1 / 0
    snapshot_date       TEXT NOT NULL,   -- date this row was last refreshed
    PRIMARY KEY (ticker, expiration, option_type, strike)
);

CREATE INDEX IF NOT EXISTS idx_options_chains_ticker
    ON options_chains(ticker, expiration);

CREATE INDEX IF NOT EXISTS idx_options_chains_snapshot
    ON options_chains(snapshot_date DESC);
```

This is a pure snapshot table: refreshing a ticker deletes all of its existing rows and
inserts the current chain. There is no accumulation across days — `snapshot_date` exists
so callers can see how fresh a given row is, not to support historical queries.

## Module: `data/options_ingestion.py`

Mirrors the structure and conventions of `data/price_ingestion.py` and
`data/security_master.py` (upsert-safe, per-ticker error isolation, `alerts` table for
failures).

### `refresh(universe: str = "sp500", max_days_out: int = 30) -> dict`

1. Get active equity tickers via
   `security_master.get_active_tickers(universe=universe, security_type="equity")`.
2. For each ticker:
   a. Call `yf.Ticker(ticker).options` to get the list of available expiration date
      strings.
   b. Keep only expirations within `max_days_out` calendar days of today. A day-window
      is used instead of "first N expirations" because not every ticker has weekly
      options — for a monthly-only name, "first 3 expirations" could span 3 months,
      while for a weekly-optionable name it spans 3 weeks. A day window behaves
      consistently across the whole universe.
   c. For each kept expiration, call `.option_chain(expiration)` and read `.calls` and
      `.puts` (both DataFrames).
   d. Delete this ticker's existing rows from `options_chains`, then insert the fresh
      rows for both calls and puts, tagged with today's `snapshot_date`.
   e. On any exception for this ticker (no options listed, network error, malformed
      response): log a warning, insert an `alerts` row (`alert_type='api_error'`,
      matching the existing pattern in `price_ingestion._log_alert`), append the ticker
      to `failed`, and continue — one ticker's failure never aborts the run.
3. Log progress every 50 tickers processed (matches the visibility of the existing
   security master / price ingestion logging).
4. Return `{"tickers_processed": int, "contracts_loaded": int, "failed": list[str]}`.

Expected runtime: ~503 tickers × (1 call for the expiration list + up to a handful of
calls for kept expirations) is a few thousand HTTP requests total. This will take
significantly longer than the sector/macro refreshes done today (likely tens of
minutes) and is expected to occasionally hit tickers with no listed options (thinly
traded names) — those are recorded in `failed`, not treated as a run failure.

### `get_chain(ticker: str, expiration: str = None) -> list[dict]`

Read helper for future screening code. Returns stored rows for `ticker`, optionally
filtered to a single `expiration`. No network calls — reads only from
`options_chains`.

## Error handling

Same philosophy as `price_ingestion.py`: per-ticker try/except, never let one bad
ticker stop the batch. Failures are both logged (`logger.warning`) and recorded in the
`alerts` table so they surface in the existing alert-delivery mechanism, not just in
console output.

## Testing

New `tests/unit/test_options_ingestion.py`, following the mocking conventions in
`tests/unit/test_security_master.py`:

- Mock `yf.Ticker` so `.options` and `.option_chain()` return controlled fixture data —
  no real network access in tests.
- Cases to cover:
  - `refresh()` inserts both calls and puts for a kept expiration.
  - Expirations beyond `max_days_out` are excluded.
  - A ticker with no options listed is recorded in `failed` and does not raise.
  - Re-running `refresh()` for a ticker replaces (not duplicates) its prior rows.
  - `get_chain()` filters correctly by ticker and by optional expiration.

## Open items resolved during review

None outstanding — schema, module boundaries, and error handling all follow existing
patterns in this codebase (`price_ingestion.py`, `security_master.py`,
`db/schema.sql`).
