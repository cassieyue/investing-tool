"""
Converts a screener candidate row into the structured JSON payload used
for the on-demand thesis prompt (via MCP store_thesis) and the digest's
per-ticker signal table — and the SHA256 hash that keys the theses cache
(ADR-06).
"""
import hashlib
import json

# ADR-06's exact hash field list. Deliberately narrower than build_payload's
# output — "sector" is static classification metadata, not a signal, so
# it's excluded to avoid busting the cache on non-signal changes. Any new
# field added to the Claude thesis prompt must be added here too, or a
# stale thesis will be served after the underlying signals change.
_HASH_FIELDS = (
    "ticker", "above_50ma", "above_200ma", "ma_alignment", "rsi",
    "macd_signal", "rs_vs_sector", "sector_rank", "ev_ebitda_ttm",
    "revenue_growth_ttm",
)


def build_payload(row: dict) -> dict:
    return {
        "ticker": row["ticker"],
        "sector": row.get("sector"),
        "sector_rank": row.get("sector_rank"),
        "above_50ma": bool(row["above_50ma"]),
        "above_200ma": bool(row["above_200ma"]),
        "ma_alignment": bool(row["ma_alignment"]),
        "rsi": round(row["rsi"], 1) if row.get("rsi") is not None else None,
        "macd_signal": row.get("macd_signal"),
        "rs_vs_sector": round(row["rs_vs_sector"], 3) if row.get("rs_vs_sector") is not None else None,
        "ev_ebitda_ttm": row.get("ev_ebitda_ttm"),
        "revenue_growth_ttm": row.get("revenue_growth_ttm"),
    }


def compute_hash(payload: dict) -> str:
    hashed = {k: payload.get(k) for k in _HASH_FIELDS}
    canonical = json.dumps(hashed, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()
