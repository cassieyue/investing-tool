"""
Qualitative risk-score bands (PRD FR-009) -- report an effective_risk_score
in an interpretable band, not just a bare number, since a ~10-item survey's
precision doesn't support fine distinctions between e.g. 61 and 64.

Also used by recommend.recommend_portfolio_scenarios() to define "one band
more/less aggressive" -- jumping to an adjacent band's midpoint score,
rather than an arbitrary point offset, ties the more-aggressive/more-
conservative variants to the same qualitative labels a person sees when
reviewing their own score.
"""

# (low, high, label) -- low is inclusive, high is exclusive except for the
# last band, which is closed on both ends (a score of exactly 100 falls in
# "Aggressive", not off the end of the table).
_BANDS = [
    (0, 20, "Conservative"),
    (20, 40, "Moderately Conservative"),
    (40, 60, "Moderate"),
    (60, 80, "Moderately Aggressive"),
    (80, 100, "Aggressive"),
]


def _band_index_for_score(score: float) -> int:
    """Returns the index into _BANDS whose [low, high) range contains score.
    Raises ValueError if score is outside 0-100, matching
    allocation_rules.recommend_split()'s equivalent guard on the same value."""
    if not (0 <= score <= 100):
        raise ValueError(f"score must be 0-100, got {score!r}")
    for i, (low, high, _label) in enumerate(_BANDS):
        if low <= score < high:
            return i
    return len(_BANDS) - 1  # score == 100 falls through the loop above


def label_for_score(score: float) -> str:
    """Returns the qualitative band label (e.g. "Moderately Aggressive") for score."""
    return _BANDS[_band_index_for_score(score)][2]


def adjacent_band_midpoint(score: float, direction: str) -> float | None:
    """
    Returns the midpoint score of the band adjacent to score's own band, in
    the given direction ("up" = more aggressive, "down" = more conservative).
    Returns None if score is already in the top band (direction="up") or
    bottom band (direction="down") -- there is no adjacent band to jump to.
    Raises ValueError for any other direction value.
    """
    if direction not in ("up", "down"):
        raise ValueError(f"direction must be 'up' or 'down', got {direction!r}")

    idx = _band_index_for_score(score)
    if direction == "up":
        if idx >= len(_BANDS) - 1:
            return None
        low, high, _label = _BANDS[idx + 1]
    else:
        if idx <= 0:
            return None
        low, high, _label = _BANDS[idx - 1]
    return (low + high) / 2
