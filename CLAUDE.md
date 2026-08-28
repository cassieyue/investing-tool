# Investment Tool

> **An automated investment research system covering market trend analysis, stock screening, signal computation, and AI-generated thesis and recommendations for solo independent investors.**

---

## Project context

**Problem**: Independent investors lack a systematic, automated pipeline to surface actionable stock ideas — manual research is slow, inconsistent, and hard to scale
**Primary user**: Solo independent investor/learner building toward institutional-quality patterns
**Builder**: Solo PM with AI assistance
**AI components**: Yes — Claude API for thesis generation from structured signals, earnings call summarization, and news sentiment classification
**Started**: 2026-06-20

---

## Output paths

All skills save their outputs to these paths. Do not change the paths — skills read this table to know where to write.

| Skill | Output file | Status | Last updated |
|-------|-------------|--------|--------------|
| Questions & Decisions | `questions.md` | Active | 2026-06-20 |
| `/pm` | *(orchestrator — see below)* | — | — |
| `/competitive-analysis` | `pm/competitive-analysis.md` | Not started | — |
| `/prd` | `pm/prd.md` | Done (Phase 1: security master foundation; incl. Decision Support addendum) | 2026-08-26 |
| `/user-story` | `pm/user-stories.md` | Done | 2026-06-20 |
| `/prioritization` | `pm/prioritization.md` | Not started | — |
| `/roadmap` | `pm/roadmap.md` | Done (v2.0: Foundation-first phasing; incl. Decision Support addendum) | 2026-08-26 |
| `/brief` | `pm/brief.md` | Done | 2026-06-20 |
| `/release-plan` | `execution/release-plan.md` | Done | 2026-06-20 |
| `/brainstorm` | `pm/brainstorm.md` | Not started | — |
| `/premortem` | `pm/premortem.md` | Not started | — |
| `/design` | *(orchestrator — see below)* | — | — |
| `/ux-brief` | `design/ux-brief.md` | Not started | — |
| `/wireframe-spec` | `design/wireframe-spec.md` | Not started | — |
| `/wireframe-html` | `design/wireframes/wireframe.html` | Not started | — |
| `/design-review` | `design/design-review.md` | Not started | — |
| `/usability-test` | `design/usability-test.md` | Not started | — |
| `/design-handoff` | `design/design-handoff.md` | Not started | — |
| `/dev` | *(orchestrator — see below)* | — | — |
| `/arch-design` | `dev/arch-design.md` | Done (v1.4, incl. Phase 0.7 + Decision Support addenda) | 2026-08-26 |
| `/tech-spec` | `dev/tech-spec.md` | Done (v1.3, incl. Phase 0.7 + Decision Support addenda) | 2026-08-26 |
| `/api-spec` | `dev/api-spec.md` | Not started | — |
| `/prompt-spec` | `dev/prompt-spec.md` | Not started | — |
| `/dev-plan` | `dev/dev-plan.md` | Done (v1.4, incl. Phase 0.7 + Decision Support addenda) | 2026-08-26 |
| `/test-plan` | `dev/test-plan.md` | Not started | — |
| `/deployment` | `dev/deployment.md` | Not started | — |
| `/code-review` | `dev/code-review.md` | Not started | — |
| `/security-review` | `dev/security-review.md` | Not started | — |
| `/perf-review` | `dev/perf-review.md` | Not started | — |
| `/bug-report` | `dev/bug-report.md` | Not started | — |
| `/dashboard` | `investment-tool.html` | Not started | — |

---

## Project status

| Deliverable | Status | Last updated |
|-------------|--------|--------------|
| Project brief | Done | 2026-06-20 |
| Competitive analysis | Not started | — |
| PRD | Done (Phase 1: security master foundation; incl. Decision Support addendum) | 2026-08-26 |
| User stories | Not started | — |
| Prioritization | Not started | — |
| Roadmap | Done (v2.0: Foundation-first phasing; incl. Decision Support addendum) | 2026-08-26 |
| UX brief | Not started | — |
| Wireframe spec | Not started | — |
| HTML mockup | Not started | — |
| Design review | Not started | — |
| Design handoff | Not started | — |
| Tech spec | Done (incl. Phase 0.7 + Decision Support addenda) | 2026-08-26 |
| Dev plan | Done (incl. Phase 0.7 + Decision Support addenda) | 2026-08-26 |
| QA test plan | Not started | — |
| Security review | Not started | — |
| Deployment guide | Not started | — |
| Code review | Not started | — |
| Performance review | Not started | — |

---

## Exec state

Exec state is tracked in `investment-tool-state.md`. Run `/run investment-tool` to resume execution from the last checkpoint.
