# Product Brainstorm — Investment Tool
> Created: 2026-06-20 | Status: Done

---

## Problem Statement
**How might we** give a solo independent investor the systematic research pipeline that institutional firms have — without the cost, complexity, or team — while building something extensible enough to grow into professional-grade use?

---

## Current Scope Summary
Ten functional areas covering the core loop:
```
Data → Signals → Screen → Thesis → Digest
```
Security master, price + financial ingestion, macro regime, sector rotation, security trend, screener, AI thesis, weekly digest (MD/HTML/PDF), backtesting.

---

## Gaps and Opportunities Identified

### 1. Live Idea Performance Tracking (Missing)
No feedback loop on whether surfaced ideas actually worked.
- Record entry date + price when a stock enters the shortlist
- Compute weekly return since first appearance
- Flag when thesis is no longer supported by signals (exit signal)
- Monthly digest section: "Ideas from 4 weeks ago — here's how they did"
- New table: `recommendations` (ticker, entry_date, entry_price, exit_date, exit_price, return_pct)

### 2. Thesis Integrity Monitoring (Missing)
AI generates thesis Monday; earnings drop Thursday; nothing catches the change.
- Define 2–3 thesis invalidation conditions per name (configurable)
- Weekly check against current signals
- Digest section: "Thesis alerts — these names need a second look"

### 3. Screener Config Profiles + Explainability (Missing)
No workflow for tuning the screener or understanding inclusion/exclusion logic.
- Named screener profiles (e.g. `growth_momentum.yaml`, `value_recovery.yaml`)
- Per-stock explain output: "AAPL excluded — RSI 74 (above 70 cap)"
- Config diff mode: run two profiles, show delta

### 4. Earnings Calendar Awareness (Missing)
A stock with great signals can collapse on a bad print; current design ignores event risk.
- Pull earnings dates from FMP for shortlist names
- Digest flag: "NVDA reports Thursday — thesis active but event risk present"
- Configurable: suppress from shortlist within N days of earnings

### 5. Universe Expansion (Architectural decision)
End goal is all US exchange-listed equities (~6,500) + ETFs (~3,400). S&P 500 is the starting dataset only.
- Security master schema designed for full universe from day one — no schema changes needed as universe grows
- `universe_tag` field on each security: `sp500`, `russell1000`, `russell3000`, `all_us_equity`, `etf`
- All pipeline jobs accept `--universe` parameter; v1 default is `sp500`
- ETFs: included in price data and RS calculations; excluded from fundamental screener
- Expansion path: S&P 500 (v1) → Russell 3000 (v2) → All US equities (v3) → + ETFs (v4)

### 6. Data Source Resilience (Underspecified)
yfinance and FMP can go down or rate-limit; PRD NFRs don't specify fallbacks.
- Fallback logic: yfinance fails → attempt FMP prices; FMP fails → log and skip
- Stale data detection: flag tickers not updated in 2+ trading days
- Pipeline health score in digest

### 7. News / Sentiment Signal — pulled forward 2026-08-25, see Phase 0.6
Current signal stack is entirely price + fundamentals; sentiment is a leading indicator.
Headline ingestion (yfinance, not NewsAPI — no key needed) and manual/interactive
classification (Claude Code, not an automated API call) built as Phase 0.6 —
see `dev/arch-design.md` §13, `dev/tech-spec.md` §24, `dev/dev-plan.md` Phase 0.6.
"Sentiment trend in signal snapshot" and "digest flag on spikes" remain deferred —
they depend on M1's signal-snapshot/digest system, which doesn't exist yet.
- ~~Daily headline scan for shortlist names via NewsAPI (free tier)~~ — scoped to `sp500` via yfinance instead (no shortlist mechanism exists yet)
- ~~Claude classifies: positive / negative / neutral + relevance~~ — done interactively through Claude Code, not an automated API call
- Sentiment trend in signal snapshot — still deferred (depends on M1)
- Digest flag on spikes — still deferred (depends on M1)

### 8. Position Sizing Guidance (Post-v1 opportunity)
Gap between "here are ideas" and "here's what to do with them."
- Volatility-based sizing: higher-vol names get smaller weights
- Concentration check: flag if 3+ names in same sector
- Simple allocation output in digest

---

## Feature Priority Map

| Feature | In PRD? | Priority | Complexity | Recommendation |
|---|---|---|---|---|
| Core pipeline (data → digest) | ✅ | P0 | High | Keep as is |
| Live idea performance tracking | ❌ | P1 | Low | Add to v1 |
| Thesis integrity monitoring | ❌ | P1 | Low | Add to v1 |
| Earnings calendar awareness | ❌ | P1 | Low | Add to v1 |
| Screener config profiles + explain | ❌ | P1 | Medium | Add to v1 |
| Custom universe support | ❌ | P1 | Low | Add to v1 (config flag) |
| Data source fallback | ❌ | P1 | Medium | Add to NFRs |
| News sentiment signal | 🔶 | P1 | Medium | In progress — Phase 0.6 (2026-08-25) |
| Position sizing guidance | ❌ | P2 | Low | Post-v1 |

---

## Recommended PRD Additions (v1)

1. **Live performance tracking** — `recommendations` table; entry price + date on shortlist entry; weekly return in digest
2. **Thesis integrity monitoring** — invalidation conditions in screener config; weekly check; alert section in digest
3. **Earnings calendar flag** — FMP earnings date lookup per shortlist name; event risk line in digest
4. **Custom universe support** — `universe` config field; custom reads from `config/tickers.txt`
5. **Data source fallback** — explicit fallback chain in NFRs; stale data detection; pipeline health score in digest
