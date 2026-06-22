# Release Plan — Investment Tool
> Created: 2026-06-20 | Builder: Solo with AI assistance

---

## v1 Goal
A fully automated weekly research digest — sector rotation rankings, screened stock shortlist, macro regime signal, and AI-generated investment theses — backed by a clean, backtestable data pipeline.

---

## Build Phases

### Phase 1 — Data Foundation (Weeks 1–2)
*Goal: reliable data in, queryable data out*

| Task | Output |
|------|--------|
| Security master — S&P 500 tickers, metadata, sector/industry | `securities` table |
| DB schema — all tables, Postgres-compatible SQL | `db/schema.sql` |
| Price ingestion — bulk 5yr historical load | `prices` table |
| Price ingestion — nightly incremental update | Scheduled job |
| Financial data ingestion — quarterly fundamentals via FMP | `financials` table |
| `security_type` field — equity / ETF / ADR / REIT | Part of security master |

**Exit criteria**: Pull any ticker's 5yr price history and last 8 quarters of financials in under 1 second.

---

### Phase 2 — Signal Computation (Weeks 3–4)
*Goal: three-level trend analysis running on a schedule*

| Task | Output |
|------|--------|
| Sector rotation scoring — RS vs SPY across 4w/13w/26w | `sector_ranks` table |
| Macro regime signal — SPX/200MA, breadth, VIX, yield curve, HY spread | `macro_signals` table |
| Individual security trend — MA structure, RSI, MACD, RS vs sector ETF | `security_trend` table |
| Scheduler — weekly macro + sector, daily security trend | cron / GitHub Actions |

**Exit criteria**: Weekly sector ranking table produces a consistent top-3 / bottom-3 output. Macro regime score updates each Monday.

---

### Phase 3 — Screener (Week 5)
*Goal: configurable filter layer that surfaces a shortlist from signal outputs*

| Task | Output |
|------|--------|
| Screener config — filters defined in YAML/JSON, not hardcode | `screener/config.yaml` |
| Screener engine — applies filters, ranks output | `screener/screener.py` |
| Shortlist output — top 5–10 names with signal summary | Structured JSON + markdown |

**Exit criteria**: Running the screener on any date produces a ranked shortlist in under 5 seconds.

---

### Phase 4 — AI Thesis Layer (Week 6)
*Goal: Claude API converts structured signals into readable theses*

| Task | Output |
|------|--------|
| Signal → structured JSON formatter | `ai/formatter.py` |
| Claude API integration — thesis generation prompt | `ai/thesis.py` |
| Earnings summarization — transcript text → key points | `ai/earnings.py` |
| Thesis storage — save generated theses with timestamp | `theses` table |

**Exit criteria**: For any screener output, a coherent 3-sentence thesis is generated and stored within 10 seconds per stock.

---

### Phase 5 — Weekly Digest + Alerting (Week 7)
*Goal: automated output that requires no manual intervention*

| Task | Output |
|------|--------|
| Digest formatter — macro + sector + shortlist + theses | `reports/digest.py` |
| Markdown output — weekly digest file | `reports/output/YYYY-MM-DD.md` |
| Email delivery — SMTP or Slack webhook | Configured alert |
| Watchlist alerts — price vs. thesis, MA crossovers | `alerts` table + notification |

**Exit criteria**: Digest arrives in inbox/Slack every Monday morning with no manual trigger.

---

### Phase 6 — Backtesting (Weeks 8–9)
*Goal: validate that screener signals had predictive value historically*

| Task | Output |
|------|--------|
| Backtest harness — replay signals on historical data | `backtesting/engine.py` |
| Signal validation — screener output vs. forward returns (1m, 3m, 6m) | `backtesting/results/` |
| Sector RS backtest — does top-3 RS sector outperform? | Summary stats |
| Report — backtest results with hit rate, avg return, Sharpe | `backtesting/report.md` |

**Exit criteria**: At least one signal (sector RS or screener composite) shows statistically meaningful forward return differential vs. random selection.

---

## What's Out of Scope for v1
- Real-time / intraday data
- Trade execution or order management
- OTC stocks
- Multi-user access or web UI
- Alternative data
- Fixed income, commodities, FX
- Factor neutrality or benchmark-relative risk (Phase 2 of the product roadmap)

---

## Key Dependencies
| Dependency | Risk | Mitigation |
|---|---|---|
| yfinance reliability | Medium — API can break or rate-limit | Add retry logic; fall back to FMP prices |
| FMP API availability | Low — paid tier is stable | Cache all fetched data locally |
| Claude API latency | Low for weekly digest | Async calls; cache theses by signal hash |

---

## Suggested Build Order
1. DB schema + security master
2. Price ingestion
3. Financial ingestion
4. Sector rotation signals
5. Macro regime signal
6. Security trend signals
7. Screener
8. Claude API thesis generation
9. Digest + alerting
10. Backtesting
