# iOS App — Design

**Date:** 2026-10-10
**Status:** Approved in conversation; awaiting written-spec review

## Goal

A native iPhone app for the investing tool, run in the iOS Simulator, covering three uses:
glancing at the market, researching tickers, and tracking the portfolio. Read-only: the app
never writes to `research.db`. Writes (`store_thesis`, `run_screener_now`) stay in Claude Code
via the MCP server.

## Decisions

| Decision | Choice | Why |
|---|---|---|
| Data path | Local read-only HTTP API + native SwiftUI app | Live data; the simulator shares the Mac's `localhost`; the same app can reach the Mac over Wi-Fi later |
| API framework | Python stdlib `http.server` | Repo convention: no requirements file, deps installed ad hoc; nothing new to install |
| Xcode project | XcodeGen `project.yml` (fallback: minimal hand-written project) | No hand-edited `.xcodeproj` in git |
| Scope | Three stages, each built, run in the simulator, and approved before the next | "All of the above" is three products; staging keeps each reviewable |

**Stages**

1. API (all endpoints below) + app shell + **Market** tab
2. **Tickers** tab: search, detail screen with trend signals, Swift Charts price chart, TTM financials
3. **Portfolio** tab: open positions by allocation with P&L vs entry and distance to stop

This spec covers all of Stage 1 in detail; Stages 2 and 3 only add SwiftUI screens over endpoints Stage 1 already serves.

## Part 1 — Local API (`api/`)

- `api/__init__.py`, `api/server.py`, `api/routes.py`
- Run: `python3 -m api.server` (from the repo root, like `python3 -m mcp_server.server`)
- Binds `127.0.0.1:8765` only. Port overridable with `INVESTING_API_PORT`.
- Every handler reads through `mcp_server/tools/read_tools.py` or `db.connection` with
  `read_only=True` (ADR-08 read-only connections; WAL lets it run during pipeline writes).
- `routes.py` holds pure functions `(path, query) -> (status, body)` so tests call them without a socket;
  `server.py` is only the `BaseHTTPRequestHandler` that dispatches to them and writes JSON.

### Endpoints (GET, JSON)

| Path | Body |
|---|---|
| `/health` | `{"ok": true}` |
| `/market` | `{"macro": {...} \| null, "sectors": [...top 5...], "sector_date": str \| null, "screener": {"profile", "run_date", "shortlist": [{"ticker", "composite_score"}...]}, "jobs": [{"job_name", "run_date", "status"}...], "undelivered_alerts": int}` |
| `/tickers?q=<text>` | up to 25 `{"ticker", "name", "sector", "security_type"}`, active securities only; ticker-prefix matches first, then name substring |
| `/tickers/{T}` | `{"ticker", "name", "sector", "industry", "security_type", "market_cap", "signals": {...} \| null, "financials": {...} \| null, "thesis": {"date", "thesis_text"} \| null}` |
| `/tickers/{T}/prices?days=N` | `[{"date", "close"}...]` oldest first, `N` 1–1260, default 252 |
| `/positions` | `{"allocations": [{"name", "positions": [{"ticker", "target_weight", "entry_date", "entry_price", "shares", "last_close", "last_date", "pnl_pct", "stop_loss_price", "pct_to_stop", "rebalance_band_pct", "status"}...], "cost_basis", "market_value", "pnl_pct"}]}` (open positions only) |

`jobs` is the latest `job_log` row per `job_name`. `pnl_pct = last_close / entry_price - 1`;
`pct_to_stop = last_close / stop_loss_price - 1`; both `null` when no price exists.

### Errors

| Case | Status |
|---|---|
| Ticker not matching `^[A-Z][A-Z0-9.\-]{0,9}$` (after upper-casing) | 400 |
| `days` not an integer in range | 400 |
| Unknown ticker | 404 |
| Unknown path | 404 |
| Non-GET method | 405 |
| Database error | 500 with the exception message |

All error bodies are `{"error": "<message>"}`. All SQL is parameterized.

### Tests

`tests/unit/test_api_routes.py`, following `tests/unit/test_read_tools.py`'s pattern:
`connection.init_schema(db_path=tmp_path/...)`, seed rows, `patch.object(config, "DB_PATH", ...)`.
One test per endpoint, plus 400/404/405 cases and the empty-database case for `/market`.

## Part 2 — iOS app (`ios/`)

```
ios/
  project.yml
  InvestingTool/
    InvestingToolApp.swift      — @main, TabView (Market / Tickers / Portfolio)
    APIClient.swift             — async URLSession; base URL constant; typed errors
    Models.swift                — Codable structs mirroring the JSON (snake_case decoding)
    MarketView.swift            — Stage 1 screen
    Components/RegimeCard.swift, SectorList.swift, ScreenerList.swift, PipelineCard.swift
    UnreachableView.swift       — "Can't reach the API" + `python3 -m api.server` hint + Retry
    Info.plist                  — NSAppTransportSecurity exception for localhost only
  InvestingToolTests/
    ModelDecodingTests.swift    — decodes Fixtures/market.json, positions.json, ticker.json
    Fixtures/*.json             — captured from the real API
```

- Deployment target iOS 18, SwiftUI only, no third-party packages. Bundle id `com.cassiayue.InvestingTool`.
- `MarketView`: regime card (badge coloured green / orange / red for Risk-On / Neutral / Risk-Off,
  score of 5, VIX, 10y–2y, SPX vs 200MA), top sectors with ▲/▼ rank change, screener shortlist
  (shows "No names passed the screen" when empty), pipeline status dot per job + alert count.
  Pull-to-refresh; loading spinner on first load.
- Tickers and Portfolio tabs show a "Coming in stage 2 / 3" placeholder in Stage 1.
- `APIClient` errors: connection refused / timeout → `UnreachableView`; non-2xx → message from `error` field.

### Verification

1. `pytest tests/unit/test_api_routes.py` passes; full suite still passes.
2. `curl localhost:8765/market` against the real DB returns the expected shape.
3. `xcodebuild test` passes on the iPhone 18 Pro simulator.
4. App launched in the simulator with the live panel attached; screenshot shows real data;
   stopping the API and pulling to refresh shows `UnreachableView`.

## Out of scope

Writes from the phone, push notifications, authentication, running on a physical device
(it needs the Mac's LAN IP in `APIClient` and a non-loopback bind, a later change),
App Store distribution.
