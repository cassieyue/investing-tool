# Investing-Tool API

Read-only JSON API over `db/research.db` for the iOS app in `ios/`.
Spec: `docs/superpowers/specs/2026-10-10-ios-app-design.md`.

## Start

From the repo root:

    python3 -m api.server

Serves `http://127.0.0.1:8765` (loopback only). Override the port with
`INVESTING_API_PORT`. No dependencies beyond the standard library.

## Endpoints (GET)

| Path | Returns |
|---|---|
| `/health` | `{"ok": true}` |
| `/market` | macro regime, top 5 sectors, screener shortlist, latest status per job, undelivered-alert count |
| `/tickers?q=` | up to 25 active securities by ticker prefix or name |
| `/tickers/{T}` | security, latest signals, TTM financials, latest thesis |
| `/tickers/{T}/prices?days=252` | daily closes, oldest first (1–1260 days) |
| `/positions` | open positions by allocation with P&L, distance to stop and rebalance band |

Errors are `{"error": "..."}` with 400 / 404 / 405 / 500.

iOS client: see [ios/README.md](../ios/README.md).
