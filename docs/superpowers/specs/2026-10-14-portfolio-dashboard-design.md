# Portfolio Dashboard — Design

**Date:** 2026-10-14
**Status:** Approved in conversation; awaiting written-spec review

## Goal

A local web dashboard for the user's **real brokerage account** (the "AI hedge fund OS" idea, built honestly):
performance vs SPY, holdings, a what-if rebalance engine, portfolio-level risk, and monitoring — all computed
from a transaction ledger and the existing `prices` table. Served by the existing `api/server.py` at
`http://127.0.0.1:8765`, always on via launchd. Replaces the hand-built one-off
`reports/output/portfolio_dashboard_cassia_2026_09_08.html`. The iOS app is not extended.

**Non-goals:** automatic trade execution (rebalances are proposals only; the user trades at the brokerage),
intraday quotes (values are as of the latest nightly close), browser-side writes, the `portfolio_positions` /
`ai_infra_2026_07` paper allocation (left untouched).

## Decisions

| Decision | Choice | Why |
|---|---|---|
| Portfolio tracked | The real brokerage account | User's choice (A); real money, benchmark vs SPY |
| Source of truth | `transactions` ledger; holdings/cash/realized P&L are derived on every request | Reconciles to the brokerage to the cent; realized round trips (MRVL/VST) would vanish from a positions-only view |
| Ledger input | Paste of the brokerage activity page text → importer CLI | User already copies this text; no CSV export or manual entry |
| Delivery | Live local page from `api/server.py` (option B) | Enables the what-if rebalance; reuses the Stage 1–3 API |
| Writes | CLI only; server stays GET-only | A browser POST to localhost is forgeable by any site (CSRF); not worth tokens for one user |
| Rebalance targets | Sleeves (core ETFs / individual stocks / cash) + per-stock cap | User's choice (C); 3 numbers instead of 12, picks stay the user's call |
| Charts | Hand-written SVG in vanilla JS, no CDN | Works offline; allows strict `default-src 'self'` CSP |

## Verified starting data (2026-10-14)

- Ledger from the user's paste: 2 ACH deposits ($5,000 on 2026-08-28 and 2026-10-05), 16 buys, 2 sells,
  3 dividends, 1 interest credit (24 records). Derived cash **$880.44** and open cost **$9,215.73** — both match the brokerage.
  The $96.17 above deposits = $89.76 realized (MRVL, VST round trips 10/05→10/06) + $6.41 dividends/interest.
- `prices` covers all 12 holdings and SPY from 2021. **AAOI and SPY stop at 2026-10-09** (other tickers 10-13):
  a fetch gap in the nightly price update, which already covers all active securities. The dashboard flags it.
- `securities.sector` is set for individual stocks; ETFs have `fund_category` instead.
- Saved profile: risk score 65; goal `general` due 2029-08-31 → `recommend_split` ≈ 55% risky. Today: 91% risky.

## Part 1 — Ledger, import, holdings (`tracking/`)

### Table `transactions` (new file in `db/migrations/` plus `db/schema.sql`, following existing conventions)

| Column | Type | Notes |
|---|---|---|
| id | INTEGER PK | |
| date | TEXT NOT NULL | ISO `YYYY-MM-DD` |
| type | TEXT NOT NULL | `deposit` `withdrawal` `buy` `sell` `dividend` `interest` `fee` |
| ticker | TEXT | NULL for deposit/withdrawal/interest/fee |
| quantity | REAL | positive for buys and sells (direction comes from `type`); NULL for cash events |
| price | REAL | NULL for cash events |
| amount | REAL NOT NULL | signed cash effect exactly as the brokerage prints it (buy −500.21, sell +642.11) |
| description | TEXT | brokerage description, with ACH `REFID:…` stripped |
| dedupe_key | TEXT NOT NULL UNIQUE | `date|type|ticker|quantity|amount|seq` |
| imported_at | TEXT NOT NULL | |

`seq` numbers identical rows within one paste (0, 1, …) so two identical same-day lots are both kept, while
re-pasting an overlapping history inserts nothing new. `amount` is never recomputed from quantity × price
(the 10/14 XOM buy is 2.860 × 174.90 = 500.214 but was charged 500.21).

### `tracking/import_activity.py` (CLI)

`pbpaste | python3 -m tracking.import_activity [--dry-run] [--expect-cash 880.44]`

- Parses the activity text format: each record starts at a `MM/DD/YYYY` date line, followed by a type line
  (`Bought`, `Sold`, `Dividend`, `Interest Income`, `Online Transfer`), a description, and either
  `TICKER` + `qty price amount` or `-- -- amount`. UI noise lines (`keyboard_arrow_right`, `Actions menu`,
  `more_vert`, `Total …`) are ignored. Sold quantities arrive negative and are stored as positive.
- Mapping: `Bought`→buy, `Sold`→sell, `Dividend`→dividend, `Interest Income`→interest,
  `Online Transfer` with positive amount→deposit, negative→withdrawal.
- **All-or-nothing:** any unrecognised record prints the raw block and aborts with no writes; the whole
  import runs in one DB transaction.
- Output: parsed rows (dry run) or `N new, M duplicates skipped`, then derived cash. `--expect-cash` exits
  non-zero on mismatch.
- A ticker not in `securities`: insert it via `security_master._upsert_instrument` (`active=1`; type and name
  from a yfinance lookup) and fetch its full price history through `data.price_ingestion` (the module
  `backfill_prices.py` uses), so the nightly incremental update covers it from then on.

### `tracking/holdings.py` (pure)

- `build_lots(transactions) -> (open_lots, closed_lots)` — FIFO matching of sells against buy lots;
  a closed lot carries buy date, sell date, quantity, cost, proceeds, realized P&L.
- `cash_balance(transactions)` = Σ amount.
- `holdings_as_of(transactions, prices, date)` → per ticker: shares, cost, close, value, unrealized P&L,
  weight, sleeve, latest price date, `stale` (its latest close is older than the as-of date, which is the
  newest close among all holdings — so a ticker the nightly fetch missed is flagged even when the rest are current).
- `reconcile()` — derived cash and open cost, for the ops card and the importer.

## Part 2 — Performance (`tracking/performance.py`, pure)

- **Daily value series** from the first deposit to the latest price date:
  `V_t = cash_t + Σ shares_t × close_t`. Holdings use `close`, **not** `adj_close`: dividends already arrive
  as ledger cash, so adjusted prices would count them twice. Non-trading days are skipped; a missing close for
  a held ticker carries the last close forward and marks the day `stale`.
- **TWR:** `r_t = V_t / (V_{t−1} + F_t) − 1`, where `F_t` = deposits − withdrawals on day t (start-of-day
  convention). Dividends, interest and fees are returns, not flows. Index = Π(1 + r_t).
- **Benchmark:** SPY `adj_close` total-return index over the same dates. Excess = TWR − SPY.
- **Dollar gain** = latest value − net deposits.
- **Max drawdown** on the TWR index (not on $ value, which deposits inflate). Always shown.
- **Volatility and Sharpe** annualised (√252) from daily TWR returns, risk-free rate from
  `portfolio.risk_metrics._risk_free_rate`. Returned as `null` with `days_available` / `days_required: 60`
  until 60 trading days exist.
- **Win rate:** closed lots with positive realized P&L (`wins/total`), and open positions with positive
  unrealized P&L (`n/total`). Counts are always returned with the ratio.
- **Contribution** per ticker = realized + unrealized P&L + its dividends, in dollars and as a percentage of
  net deposits (so contributions plus interest and fees add up to the dollar gain; a share of a negative total
  would flip signs).
- Ranges `1M`, `3M`, `YTD`, `ALL` are computed by slicing the series and rebasing the indices to 1.0.

## Part 3 — Rebalance what-if (`portfolio/rebalance.py`, pure)

### `config/sleeves.yaml` (committed; user-edited)

```yaml
core:   {target: 0.50, tickers: [VOO, VUG, VTV, VEA, SMH]}
stocks: {target: 0.40, max_position: 0.10}   # any ticker not listed in core
cash:   {target: 0.10}
drift_band: 0.05          # absolute: act only when a sleeve is >5 points off target
min_trade: 25             # dollars
max_drawdown_alert: 0.15
```

Validation: targets sum to 1.0 (±0.001), all in [0, 1]; invalid config → the rebalance and monitoring
endpoints return an error naming the bad field; performance still renders.

### `propose(holdings, cash, config, new_cash=0, overrides=None, no_sells=False)`

1. Total = holdings value + cash + `new_cash`; sleeve targets from config, replaced by `overrides`.
2. Within a sleeve, holdings keep their current relative weights. Target per ticker =
   sleeve target × its share of the sleeve. In `stocks`, any ticker above `max_position` is capped and the
   excess goes to the cash target.
3. A sleeve within `drift_band` of its target generates no trades, except cap trims, which always apply.
4. `no_sells`: only buys, funded from cash above the cash target plus `new_cash`, filling the most
   underweight sleeves first, pro rata within each sleeve.
5. Trades under `min_trade` are dropped. Quantities are fractional (`amount / close`, 3 dp).
6. Each sell carries the estimated realized P&L from FIFO lots, `short_term` (held < 365 days), and
   `wash_sale_risk` when it is a loss and the same ticker was bought within the prior 30 days.
7. Returns trades plus before/after sleeve weights and the model reference split
   (`recommend_split(effective_risk_score, horizon)` from the latest profile and the active `general` goal),
   shown as a reference only.

There is no apply step: the user trades at the brokerage and pastes the activity into the importer.

## Part 4 — Portfolio risk (`portfolio/portfolio_risk.py`, pure)

Built on current weights × each holding's trailing 252-day returns (valid now, unlike TWR-based Sharpe):

- Portfolio annualised volatility; beta vs SPY.
- 1-day historical **VaR 95%** and **expected shortfall** (mean of returns beyond VaR), in % and $.
- **Exposure:** stocks by `securities.sector`, ETFs by `fund_category`, plus cash.
- **Correlated pairs** with 252-day correlation > 0.8.
- **Stress test:** 2022 bear market (2022-01-03 → 2022-10-12) replayed on today's weights; tickers without
  prices for the whole window are listed under `excluded` and their weight is reported. (2008 isn't possible:
  history starts in 2021.)
- **Drawdown gauge:** current TWR drawdown vs `max_drawdown_alert`.
- Reuses `risk_metrics.py`. Its two failing tests
  (`test_compute_risk_profile_matches_independently_computed_volatility_and_sharpe`,
  `..._sortino_uses_only_downside_returns`) are diagnosed and fixed first.

## Part 5 — Monitoring and ops (computed per request; nothing stored)

**Monitoring list**, ordered by severity:
- Sleeve outside `drift_band`; position over `max_position`; drawdown beyond `max_drawdown_alert`.
- Stale holding price (older than the newest close among holdings).
- Earnings in the next 30 days from `earnings_calendar`; a missing or past date shows as "date unknown".
- Holdings headlines from the last 7 days in `news_headlines` (not `dismissed`), with sentiment when classified.

**Ops card:** latest run and status per job from `job_log`; a warning if `nightly` is > 36 h old; ledger
reconciliation (derived cash, open cost, last import time); count of undelivered `alerts` rows (count only).

## Part 6 — API, page, always-on

### Routes (GET, JSON; added to `api/routes.py`, pure functions as before)

| Path | Body |
|---|---|
| `/dashboard/summary` | hero metrics, reconciliation, as-of date |
| `/dashboard/performance?range=1M|3M|YTD|ALL` | TWR + SPY series, metrics |
| `/dashboard/holdings` | holdings table with sleeve, contribution, stale flags |
| `/dashboard/rebalance?new_cash=&core=&stocks=&cash=&no_sells=` | proposal; overrides validated (0–1, sum 1) → 400 on bad input |
| `/dashboard/risk` | Part 4 |
| `/dashboard/monitor` | Part 5 list + ops card |

Existing iOS routes are unchanged.

### Static page

- `server.py` serves `GET /` → `api/static/dashboard.html` and `GET /static/<name>` for an explicit allowlist
  (`dashboard.js`, `dashboard.css`); anything else → 404. HTML/JS/CSS get correct Content-Types and
  `Content-Security-Policy: default-src 'self'`; the JSON routes keep their current behaviour, Host-header guard included.
- Layout, top to bottom: hero row (value, TWR vs SPY, $ gain, max drawdown, Sharpe or "n/60 days");
  equity curve with range toggles; holdings table; rebalance what-if (new-cash input, sleeve sliders,
  no-sells toggle, trade table, before→after sleeve bars with a dashed model line); risk cards; monitoring
  list; ops card. Light and dark themes via `prefers-color-scheme`. Every panel shows its own error state
  so one failing endpoint doesn't blank the page.

### `scheduler/com.cassiayue.investing-tool.dashboard.plist`

`python3 -m api.server` from the repo root, `RunAtLoad` + `KeepAlive`, stdout/stderr to `logs/`. Loading it
with `launchctl` is a step the user confirms at install time.

## Testing

- Unit tests in `tests/unit/` using a **synthetic** activity-text fixture in the brokerage format (real
  history only lives in the gitignored DB):
  - parser: every record type, UI-noise lines, negative sold quantities, an unknown record aborting with no writes
  - dedupe: re-import inserts 0; identical same-day lots both kept
  - FIFO lots and realized P&L, including a partial round trip
  - TWR on a hand-calculated 3-day series with a mid-period deposit; dividends as return, not flow;
    holdings valued at `close` and the benchmark at `adj_close`
  - Sharpe `null` below 60 days; drawdown on the index, not on value
  - rebalance: inter-sleeve moves, drift band no-op, cap trim, no-sells, min trade, short-term and
    wash-sale flags, config validation
  - VaR/ES on a known return series; stress-test exclusions
  - routes: JSON shapes, 400 on bad overrides; server: `/` returns HTML with the CSP header, non-allowlisted
    static path → 404, non-GET still rejected
- **Acceptance on real data:** after importing the user's paste, derived cash = $880.44 and open cost = $9,215.73.
- **Browser check** of the running dashboard in the preview pane (light and dark).

## Build order

1. Ledger + importer + holdings + reconciliation (acceptance check passes)
2. Performance + server static route + page shell (hero, equity curve, holdings)
3. Rebalance what-if
4. Portfolio risk (fixing the two failing `risk_metrics` tests first)
5. Monitoring + ops card + launchd agent

Each step ends with tests passing and the dashboard viewed in the browser before the next starts.
