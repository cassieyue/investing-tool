# Research System — Questions & Decisions Log

> Open P0 questions block step progression. P1 questions block phase sign-off. P2 questions are carried forward.

---

## Open Questions

| # | Question | Priority | Phase raised | Owner | Affected docs |
|---|----------|----------|--------------|-------|---------------|

---

## Resolved Decisions

| # | Question | Priority | Phase raised | Owner | Affected docs | Decision | Date resolved |
|---|----------|----------|--------------|-------|---------------|----------|---------------|
| 1 | Is the v1 output layer digest/report only or include a Streamlit UI? | P1 | A — Round 1 | PM | `pm/prd.md`, `pm/brief.md`, `execution/release-plan.md` | Digest only (markdown + email/Slack). No UI in v1. Design phase is N/A. | 2026-06-20 |
| 2 | FMP free vs. paid tier? | P1 | A — Round 1 | PM | `pm/prd.md` (FD-03) | Proceed with FMP free tier. Point-in-time data not available — backtest results will have minor look-ahead risk; acceptable for learning. Upgrade to Starter (~$20/mo) when backtesting accuracy becomes a priority. | 2026-06-20 |
| 3 | Yield curve data source? | P1 | A — Round 1 | PM | `pm/prd.md` (MR-01), `dev/tech-spec.md` | FRED API (Federal Reserve). Pulls actual 10Y and 2Y Treasury yields weekly. Free, no key required for basic access, official source. | 2026-06-20 |
| 5 | Universe scope — S&P 500 only or design for full US market? | P1 | A — Round 1 | PM | `pm/prd.md` (SM-01–06), `pm/brief.md`, `execution/release-plan.md` | Schema designed for full US market (~10,000 instruments: all equities + ETFs) from day one. v1 populates S&P 500 only. Expansion path: S&P 500 → Russell 3000 → All US equities → + ETFs. | 2026-06-20 |
| 4 | Email delivery — smtplib vs. SendGrid? | P2 | A — Round 1 | PM | `pm/prd.md` (WD-03–07) | No email. Output is user-selected format: MD, HTML, or PDF. Prompted at run time; default MD after 30s timeout. | 2026-06-20 |
