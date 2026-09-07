<!-- mcp_server/README.md -->
# Investing-Tool MCP Server

Exposes 10 tools to Claude Code over stdio (ADR-08, arch-design.md §7).

## Install

This project has no `requirements.txt`/`pyproject.toml` by established
convention (dependencies are installed ad hoc — see the plan's
reconciliation notes). Install the one dependency this server needs:

    pip install mcp

The server requires `python3` specifically — this machine (and `.mcp.json`,
which Claude Code uses to auto-start the server) has no bare `python` on
PATH, only `python3`.

## Start

Registered in the project's `.mcp.json` — Claude Code starts it
automatically per-session. To run it standalone for debugging:

    python3 -m mcp_server.server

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
