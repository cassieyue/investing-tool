"""
Continuous, score-driven mapping from an investor's effective risk score
and a goal's horizon to the fraction of that goal's capital allocated to
the optimal risky portfolio vs. the risk-free asset (cash / T-bills, not
purchased by this tool) — the goal-specific half of the two-fund
separation theorem. Replaces the old 3-bucket (conservative/moderate/
aggressive) lookup (ADR-38). The risky portfolio's own composition is
computed by portfolio/optimizer.py, not here.
"""

# (horizon_years, adjustment) anchor points — same tuning as the old
# discrete buckets (conservative/moderate/aggressive +/- these values),
# now interpolated between rather than jumped between, so there are no
# cliff effects except at the near-term hard ceiling below.
_HORIZON_ANCHORS = [(0, -0.20), (3, -0.10), (7, 0.0), (15, 0.10)]

_NEAR_TERM_HORIZON_YEARS = 3
_NEAR_TERM_CEILING = 0.30
_MIN_FRACTION = 0.05
_MAX_FRACTION = 0.95


def _horizon_adjustment(horizon_years: float) -> float:
    h = max(0.0, horizon_years)
    if h >= _HORIZON_ANCHORS[-1][0]:
        return _HORIZON_ANCHORS[-1][1]
    for (x0, y0), (x1, y1) in zip(_HORIZON_ANCHORS, _HORIZON_ANCHORS[1:]):
        if x0 <= h <= x1:
            t = (h - x0) / (x1 - x0)
            return y0 + t * (y1 - y0)
    return _HORIZON_ANCHORS[0][1]  # h < 0 already clamped to 0.0 above, unreachable in practice


def recommend_split(effective_risk_score: float, horizon_years: float) -> float:
    """
    Returns the fraction (0.0-1.0) of a goal's capital to allocate to the
    optimal risky portfolio; the remainder goes to the risk-free asset.
    effective_risk_score must be 0-100 (raises ValueError otherwise).
    Negative horizon_years (a goal whose target_date already passed) is
    treated as 0. Goals under 3 years get a hard ceiling of 0.30 regardless
    of score. Final result clamped to [0.05, 0.95].
    """
    if not (0 <= effective_risk_score <= 100):
        raise ValueError(f"effective_risk_score must be 0-100, got {effective_risk_score!r}")

    rounded_score = round(effective_risk_score / 5) * 5
    base = 0.10 + (rounded_score / 100) * 0.85
    final = base + _horizon_adjustment(horizon_years)

    if horizon_years < _NEAR_TERM_HORIZON_YEARS:
        final = min(final, _NEAR_TERM_CEILING)

    return round(min(max(final, _MIN_FRACTION), _MAX_FRACTION), 4)
