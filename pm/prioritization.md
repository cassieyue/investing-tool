# Feature Prioritization — Investment Tool
> Version: 1.0 | Created: 2026-06-22 | Status: Active

---

## Feature Priority Matrix

Impact: **High** = directly enables the weekly digest or a core success criterion | **Medium** = improves quality but digest works without it | **Low** = enhancement
Effort: **Low** = < 1 day | **Medium** = 1–3 days | **High** = 3+ days

| Feature | PRD ref | Priority | Impact | Effort | Milestone |
|---------|---------|----------|--------|--------|-----------|
| Security master + DB schema | §2.1 | P0 | High | Medium | M1 W1 |
| Price ingestion (bulk + nightly) | §2.2 | P0 | High | Medium | M1 W1–2 |
| Financial data ingestion | §2.3 FD-01–05 | P0 | High | Medium | M1 W2 |
| FRED data ingestion | §2.4a | P0 | Medium | Low | M1 W2 |
| Macro regime signal | §2.4 | P0 | High | Low | M1 W3 |
| Sector rotation signal | §2.5 | P0 | High | Low | M1 W3 |
| Individual security trend signals | §2.6 | P0 | High | Medium | M1 W4 |
| Screener engine + YAML config | §2.7 SC-01–06 | P0 | High | Medium | M1 W5 |
| Screener profiles + explainability | §2.14 | P0 | High | Low | M1 W5 |
| AI thesis generation | §2.8 AI-01–05 | P0 | High | Low | M1 W6 |
| Weekly digest (MD / HTML / PDF) | §2.9 WD-01–07 | P0 | High | Medium | M1 W7 |
| Backtesting module | §2.10 | P0 | High | High | M2 W8–9 |
| Live idea performance tracking | §2.11 | P0 | Medium | Low | M2 W9 |
| Thesis integrity monitoring | §2.12 | P0 | Medium | Low | M2 W10 |
| Earnings calendar awareness | §2.13 | P0 | Medium | Low | M2 W10 |
| Consensus estimates | FD-06 | P1 | Medium | Medium | M3 |
| Earnings surprise tracking | FD-07 | P1 | Medium | Low | M3 |
| Watchlist mode | SC-07 | P1 | Medium | Low | M3 |
| Earnings summarization (Claude) | AI-06 | P1 | Low | Low | M3 |
| Watchlist alert commentary (Claude) | AI-07 | P1 | Low | Low | M3 |
| Slack delivery | WD-08 | P1 | Medium | Low | M3 |
| Watchlist alerts in digest | WD-09 | P1 | Medium | Low | M3 |

---

## Sequencing Constraints

The base layer has a strict dependency chain — nothing in it can be parallelised:

```
Security master
  └── Price ingestion (needs ticker list)
        └── FRED ingestion (parallel with price, same week)
        └── Financial ingestion (parallel with price, same week)
              └── Macro regime (needs price + FRED)
              └── Sector rotation (needs sector ETF prices)
              └── Security trend (needs individual stock prices)
                    └── Screener (needs all three signal tables)
                          └── AI thesis (needs screener output)
                                └── Weekly digest (needs all of the above)
```

Once M1 is complete, M2 features have no mutual dependencies and can be built in any order:

```
Backtesting     ──┐
Live tracking   ──┤── All independent; any order is fine
Thesis integrity──┤
Earnings calendar─┘
```

---

## Key Trade-off Decisions

**1. SQLite to start, Postgres-compatible SQL throughout**
All SQL written to Postgres standard (NF-01) so migration is a config change, not a rewrite. SQLite removes all infrastructure overhead for a solo local build.

**2. S&P 500 universe in v1**
~500 equities + ~15 ETF/macro instruments is manageable on free/low-cost API tiers. The schema handles 10,000+ instruments (SM-01) — expanding to Russell 1000 is a data ingestion job, not an architectural change.

**3. Weekly cadence, no real-time**
Weekly signals are sufficient for the target use case (swing/position research). No always-on server required. Eliminates WebSocket infrastructure, rate-limit management at intraday frequency, and real-time state management entirely.

**4. yfinance primary, FMP fallback**
yfinance is free and covers S&P 500 cleanly. FMP fallback (NF-08) protects against outages. FMP is already paid for fundamentals — using it as a price fallback adds no incremental cost.

**5. Backtesting in M2, not M1**
Backtesting is P0 in the PRD but scheduled for M2. Reason: it requires 5 years of clean price data and a working signal pipeline — both only exist after M1. Building it in M1 would mean building on an unvalidated foundation. This is sequencing, not deprioritisation.

**6. Digest-only output, no web UI in v1**
A Streamlit dashboard adds significant build complexity without changing the research workflow. A well-formatted HTML or PDF digest is fully readable in any browser. UI deferred to v2 if the digest format proves limiting.

**7. Screener explainability (§2.14) shipped with screener (M1 W5)**
Explainability (per-stock pass/fail per filter) is not a separate feature — it's part of the screener's output contract. Building it separately would require retrofitting. Shipping together keeps the screener's interface clean from day one.
