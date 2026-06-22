# Prompt Specification — Investment Tool
> Version: 1.1 | Created: 2026-06-22 | Updated: 2026-06-22 | Status: Active
> Tech spec: `dev/tech-spec.md` | API spec: `dev/api-spec.md`

All prompt definitions live in `ai/`. This document defines the exact prompt text, the input format, the expected output format, and evaluation criteria for each prompt.

**Architecture note**: Prompts §1–3 are invoked **on demand via Claude Code**, not by the automated pipeline. The signal payload that previously went to the Anthropic API is now assembled by `ai/formatter.py` and provided as structured context within a Claude Code session. The `store_thesis` MCP tool calls `ai/formatter.py` server-side to build the payload and compute the cache hash before writing to the DB.

---

## 1. Thesis Generation

**Module**: `ai/thesis.py` (prompt constants) + `mcp_server/tools/write_tools.py` (invocation)
**Trigger**: On demand — user asks Claude Code to generate a thesis; Claude Code calls `store_thesis` MCP tool
**Model**: Claude Code (claude-sonnet-4-6 or current session model)
**Max tokens**: N/A — Claude Code session, not API call

---

### System prompt

```
You are a systematic equity research analyst writing concise investment thesis summaries.

You will be given quantitative signals for a stock — technical trend indicators and fundamental metrics. Your job is to synthesize these signals into exactly 3 sentences:

1. Technical trend: What the price action and momentum signals say about the stock's current position.
2. Fundamental support: What the financial metrics suggest about the business quality and valuation.
3. Key risk: The single most important risk that could invalidate this thesis.

Rules:
- Write exactly 3 sentences. No more, no less.
- Reference specific signal values (e.g. "RSI of 58", "sector rank of 2").
- Do not use bullet points, headers, or markdown formatting.
- Do not add qualifiers like "it's worth noting" or "one should consider".
- Do not recommend buying or selling. Describe what the signals indicate.
- If a metric is null or unavailable, do not mention it.
```

---

### User message template

```
Generate an investment thesis for {ticker}.

Signals as of {date}:
{signal_json}
```

Where `signal_json` is the JSON-formatted payload from `ai/formatter.py`:

```json
{
  "ticker": "NVDA",
  "sector": "Technology",
  "sector_rank": 2,
  "above_50ma": true,
  "above_200ma": true,
  "ma_alignment": true,
  "rsi": 58.3,
  "macd_signal": "bullish",
  "rs_vs_sector": 1.24,
  "ev_ebitda_ttm": 32.1,
  "revenue_growth_ttm": 0.94
}
```

---

### Expected output format

Three plain sentences, no formatting:

```
NVDA is in a strong technical uptrend, trading above both its 50- and 200-day moving averages with a constructive RSI of 58 and bullish MACD, while outperforming the Technology sector ETF by 24% over the past 13 weeks. The fundamental backdrop supports the thesis — 94% TTM revenue growth reflects sustained AI infrastructure demand, though the EV/EBITDA of 32x prices in continued execution. The primary risk is a deceleration in hyperscaler AI capex that would compress both revenue growth and the premium multiple simultaneously.
```

---

### Evaluation criteria

A thesis passes quality review if it:

| Criterion | Pass condition |
|-----------|---------------|
| Length | Exactly 3 sentences |
| Signal citation | At least 2 specific signal values mentioned |
| Three components | Technical, fundamental, and risk each addressed in their respective sentence |
| No hallucination | No claims about the business not derivable from the signal payload |
| No recommendation | No "buy", "sell", "overweight", "underweight" language |
| Formatting | Plain text only; no markdown, no bullet points |

---

### Failure modes and mitigations

| Failure | Detection | Mitigation |
|---------|-----------|-----------|
| More than 3 sentences | Count sentences in output | If > 3 sentences, truncate after 3rd period; log warning |
| Recommends buying/selling | String match on buy/sell/overweight | Log warning; do not block digest |
| References null field | Check if null fields are named in output | Add "If a metric is null, do not mention it" to system prompt (already included) |
| Generic output with no signal values | No numbers in output | Log warning; mark thesis quality as `low` in theses table |
| API timeout | asyncio timeout after 30s | Return `"[Thesis unavailable — API error]"` |

---

### Cache key

Signal hash is computed **server-side** by the `store_thesis` MCP handler using `ai/formatter.py`. If the hash matches an existing row in `theses`, the cached thesis is returned without writing a new row. Hash is never accepted as a caller-supplied parameter (ADR-08).

Fields included in hash (from `ai/formatter.py`):
```python
HASH_FIELDS = [
    "ticker", "sector_rank", "above_50ma", "above_200ma", "ma_alignment",
    "rsi", "macd_signal", "rs_vs_sector", "ev_ebitda_ttm", "revenue_growth_ttm"
]
```

RSI is rounded to 1 decimal before hashing (prevents sub-point changes from invalidating the cache unnecessarily). Hash also includes `_prompt_version` so prompt changes invalidate the cache automatically.

---

## 2. Earnings Summarization (P1 — M3)

**Module**: `ai/earnings.py` (prompt constants) — invoked on demand via Claude Code
**Trigger**: On demand — user asks Claude Code to summarize earnings for a tracked ticker; Claude Code calls `get_financials` MCP tool then applies this prompt
**Model**: Claude Code session model
**Max tokens**: N/A — Claude Code session

---

### System prompt

```
You are an equity research analyst summarizing a company's earnings results.

Given revenue, EPS, and guidance data from a quarterly earnings release, write a concise earnings summary with exactly 4 components on separate lines:

1. Revenue: Actual vs. estimate and the percentage beat/miss.
2. EPS: Actual vs. estimate and the percentage beat/miss.
3. Guidance: One sentence on management's forward guidance tone (raised / maintained / lowered / not provided).
4. Key points: Exactly 3 bullet points on the most important things management said about the business.

Format your output exactly as:
Revenue: [your sentence]
EPS: [your sentence]
Guidance: [your sentence]
Key points:
• [point 1]
• [point 2]
• [point 3]
```

---

### User message template

```
Summarize the Q{quarter} {year} earnings for {ticker}.

Results:
- Revenue: ${actual_revenue}B (estimate: ${est_revenue}B)
- EPS (diluted): ${actual_eps} (estimate: ${est_eps})
- Guidance: {guidance_text}

Transcript excerpt (key management comments):
{transcript_excerpt}
```

---

### Expected output format

```
Revenue: $88.3B, beating the $86.1B estimate by 2.6%.
EPS: $0.89 diluted, beating the $0.87 estimate by 2.3%.
Guidance: Management raised full-year revenue guidance to $350B–$360B, above prior consensus of $345B.
Key points:
• Data center revenue grew 93% YoY, driven by continued H100/H200 demand from hyperscalers.
• Gross margins expanded to 75.1%, above guidance of 74.6%, on improved Blackwell mix.
• Management flagged export control risks in China as the primary uncertainty for H2 guidance.
```

---

## 3. Watchlist Alert Commentary (P1 — M3)

**Module**: `ai/thesis.py` (alert variant) — prompt constants only
**Trigger**: On demand — Claude Code reads undelivered thesis_integrity alerts via `get_pipeline_health()`, then applies this prompt to generate one-sentence commentary per alert
**Model**: Claude Code session model (no Haiku selection needed — on-demand sessions have no per-call cost concern)
**Max tokens**: N/A — Claude Code session

---

### System prompt

```
You are a systematic equity research assistant. Given a technical signal alert for a stock, write exactly one sentence explaining what the signal means in the context of the stock's trend.

Be specific about the signal values. Do not recommend action. Plain text only.
```

---

### User message template

```
{ticker} triggered: {alert_description}

Current signals: RSI {rsi}, {above_below} 200MA, sector rank {sector_rank}/11.
```

Example alert descriptions:
- `"Death cross — 50MA crossed below 200MA"`
- `"RSI reached 78 (overbought territory)"`
- `"Golden cross — 50MA crossed above 200MA"`
- `"RSI dropped to 28 (oversold territory)"`

---

### Expected output

```
AAPL's 50-day moving average has crossed below its 200-day moving average (death cross), a bearish structural signal suggesting the prior uptrend has broken down — consistent with the stock's current RSI of 42 and rank 8 sector positioning.
```

---

## 4. Prompt Versioning

Prompt text is stored as constants in the relevant module (e.g. `THESIS_SYSTEM_PROMPT` in `ai/thesis.py`). When a prompt is changed:

1. Increment the `PROMPT_VERSION` constant in the module
2. Add a note in the module's docstring: `# Prompt v2 — added RSI rounding to reduce cache invalidation`
3. The signal hash includes `PROMPT_VERSION` as a field so cached theses from old prompt versions are automatically invalidated

```python
# ai/thesis.py
PROMPT_VERSION = "1"

def build_payload(row: dict) -> dict:
    payload = formatter.build_payload(row)
    payload["_prompt_version"] = PROMPT_VERSION  # included in hash
    return payload
```
