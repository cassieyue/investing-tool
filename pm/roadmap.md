# Product Roadmap — Investment Tool
> Version: 1.0 | Created: 2026-06-22 | Status: Active

---

## Milestone Overview

| Milestone | Focus | Duration | Status |
|-----------|-------|----------|--------|
| M1 — Working Pipeline | Data in → Digest out | Weeks 1–7 | Not started |
| M2 — Intelligence Layer | Validation + tracking | Weeks 8–10 | Not started |
| M3 — Hardening | P1 features + reliability | Weeks 11–13 | Not started |
| v2 — Scale | Universe expansion + institutional patterns | TBD | Backlog |

---

## M1 — Working Pipeline (Weeks 1–7)

**Goal**: End-to-end weekly digest with no manual steps. Data ingests, signals compute, stocks are screened, AI theses are generated, and a formatted report lands every Monday morning.

### What's included

| Component | PRD section | Build week |
|-----------|-------------|------------|
| Security master + DB schema | §2.1 | Week 1 |
| Price ingestion (bulk + nightly) | §2.2 | Weeks 1–2 |
| Financial data ingestion (FMP) | §2.3 | Week 2 |
| FRED data ingestion | §2.4a | Week 2 |
| Macro regime signal | §2.4 | Week 3 |
| Sector rotation signal | §2.5 | Week 3 |
| Individual security trend signals | §2.6 | Week 4 |
| Stock screener + config profiles | §2.7, §2.14 | Week 5 |
| AI thesis generation | §2.8 | Week 6 |
| Weekly digest (MD / HTML / PDF) | §2.9 | Week 7 |

### Exit criteria
- Digest runs on Monday morning without any manual trigger
- Digest contains: macro regime classification, top/bottom 3 sectors, top 10 shortlist with signal snapshots and AI theses, pipeline health section
- All P0 requirements in §2.1–§2.9 and §2.14 pass acceptance criteria

### What this unlocks
The core loop is working: data → signals → screener → thesis → digest. Every subsequent milestone adds validation, tracking, and polish on top of a proven foundation.

---

## M2 — Intelligence Layer (Weeks 8–10)

**Goal**: Validate that signals have predictive value and track live idea performance automatically. The digest becomes accountable, not just informative.

### What's included

| Component | PRD section | Build week |
|-----------|-------------|------------|
| Backtesting module | §2.10 | Weeks 8–9 |
| Live idea performance tracking | §2.11 | Week 9 |
| Thesis integrity monitoring | §2.12 | Week 10 |
| Earnings calendar awareness | §2.13 | Week 10 |

### Exit criteria
- Backtest report produced for `growth_momentum` profile: hit rate, avg excess return, Sharpe estimate, look-ahead caveat stated
- "Past ideas" section appears in weekly digest showing entry-to-current returns vs. SPY
- "Thesis alerts" section appears in digest when invalidation conditions trigger
- Earnings event risk flag appears inline for any shortlist name reporting within 7 days

### What this unlocks
The system goes from a research tool to a performance-accountable research tool. Users can see whether prior screener outputs translated to returns and whether active ideas are degrading before they visibly break.

---

## M3 — Hardening (Weeks 11–13)

**Goal**: Deliver all P1 features and achieve the primary reliability success criterion: zero manual triggers for 4 consecutive weeks.

### What's included

| Component | PRD ref | Notes |
|-----------|---------|-------|
| Consensus estimates (FMP) | FD-06 | Adds forward EPS/revenue to signal payload and screener |
| Earnings surprise tracking | FD-07 | Beat/miss stored per reported quarter |
| Watchlist mode | SC-07 | Named watchlist screened separately in digest |
| Earnings summarization (Claude) | AI-06 | Transcript → revenue, EPS, guidance tone, 3 key points |
| Watchlist alert commentary (Claude) | AI-07 | One-sentence explanation on MA crossover or RSI extreme |
| Slack delivery | WD-08 | Digest summary posted to configured webhook |
| Watchlist alerts in digest | WD-09 | Named watchlist section with per-ticker alerts |

### Exit criteria
- SC-1 met: zero manual triggers for 4 consecutive weeks
- Slack message arrives every Monday with digest summary
- Watchlist section in digest surfaces alerts on triggered signals

---

## v2 — Scale (Post-v1, No Fixed Timeline)

**Goal**: Expand universe coverage and add institutional-quality analytical patterns. Starts after M3 is stable for at least one full month.

| Feature | Notes |
|---------|-------|
| Russell 1000 universe | Schema already supports it; data ingestion change only |
| Russell 3000 universe | ~3,000 tickers; performance target re-evaluation required |
| News / sentiment signal | NLP on headlines; requires a news data provider |
| Factor exposure tracking | Beta, momentum, value, quality attribution per name |
| Benchmark-relative tracking | Returns vs. sector ETF, not just SPY |
| Position sizing guidance | Volatility-adjusted or Kelly criterion |
| Web UI (Streamlit) | Optional — digest-only remains the default output model |
| Alternative data | Post-v2 exploration only |

---

## Key Risks

| Risk | Impact | Mitigation |
|------|--------|------------|
| yfinance reliability | Data gaps break signal computation | FMP fallback per NF-08; gap detection per PD-04 |
| FMP tier limits or API changes | Financial data unavailable | Cache all fetched data locally; monitor quota |
| FRED API downtime | Yield curve factor missing | Graceful degradation per US-05: skip factor, log warning, score from 4 factors |
| Backtesting shows no signal value | Undermines screener confidence | Treat as a signal to revise filter thresholds, not a system failure |
| Claude API cost at scale | Thesis generation cost grows with universe | Signal hash caching (AI-03) eliminates redundant calls; cost scales with new signals only |
