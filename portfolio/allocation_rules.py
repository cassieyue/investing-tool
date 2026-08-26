"""
Rules-based mapping from an investor's risk tolerance and time horizon to
the fraction of capital allocated to the optimal risky portfolio vs. the
risk-free asset (cash / T-bills, not purchased by this tool) — the
investor-specific half of the two-fund separation theorem. The risky
portfolio itself (same for every investor) is computed by
portfolio/optimizer.py, not here.
"""

_VALID_RISK_TOLERANCES = ("conservative", "moderate", "aggressive")

# risk_tolerance -> base risky fraction; adjusted by horizon below
_BASE_RISKY_FRACTION = {
    "conservative": 0.30,
    "moderate": 0.60,
    "aggressive": 0.90,
}


def _horizon_adjustment(horizon_years: int) -> float:
    """Longer horizon tolerates more risky-asset exposure; a short horizon
    pulls toward safety regardless of stated risk tolerance."""
    if horizon_years >= 15:
        return 0.10
    if horizon_years >= 7:
        return 0.0
    if horizon_years >= 3:
        return -0.10
    return -0.20


def recommend_split(risk_tolerance: str, horizon_years: int) -> float:
    """
    Returns the fraction (0.0-1.0) of capital to allocate to the optimal
    risky portfolio; the remainder goes to the risk-free asset. Clamped to
    [0.05, 0.95] so no investor profile results in an all-or-nothing split.
    Raises ValueError for an invalid risk_tolerance.
    """
    if risk_tolerance not in _VALID_RISK_TOLERANCES:
        raise ValueError(f"Invalid risk_tolerance {risk_tolerance!r} — must be one of {_VALID_RISK_TOLERANCES}")
    base = _BASE_RISKY_FRACTION[risk_tolerance]
    adjusted = base + _horizon_adjustment(horizon_years)
    return round(min(max(adjusted, 0.05), 0.95), 2)
