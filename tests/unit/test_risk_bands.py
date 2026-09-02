"""
Unit tests for portfolio/risk_bands.py. Pure functions, no DB.
"""
import pytest


def test_label_for_score_covers_all_five_bands():
    from portfolio import risk_bands
    assert risk_bands.label_for_score(0) == "Conservative"
    assert risk_bands.label_for_score(10) == "Conservative"
    assert risk_bands.label_for_score(20) == "Moderately Conservative"
    assert risk_bands.label_for_score(39) == "Moderately Conservative"
    assert risk_bands.label_for_score(40) == "Moderate"
    assert risk_bands.label_for_score(59) == "Moderate"
    assert risk_bands.label_for_score(60) == "Moderately Aggressive"
    assert risk_bands.label_for_score(79) == "Moderately Aggressive"
    assert risk_bands.label_for_score(80) == "Aggressive"
    assert risk_bands.label_for_score(100) == "Aggressive"


def test_adjacent_band_midpoint_up_from_middle_band():
    from portfolio import risk_bands
    # 63 -> Moderately Aggressive (60-80) -> up -> Aggressive (80-100) -> midpoint 90
    assert risk_bands.adjacent_band_midpoint(63, "up") == pytest.approx(90.0)


def test_adjacent_band_midpoint_down_from_middle_band():
    from portfolio import risk_bands
    # 63 -> Moderately Aggressive (60-80) -> down -> Moderate (40-60) -> midpoint 50
    assert risk_bands.adjacent_band_midpoint(63, "down") == pytest.approx(50.0)


def test_adjacent_band_midpoint_returns_none_when_no_band_above():
    from portfolio import risk_bands
    # already in the top band (Aggressive, 80-100) -> no "up" variant
    assert risk_bands.adjacent_band_midpoint(90, "up") is None
    assert risk_bands.adjacent_band_midpoint(100, "up") is None


def test_adjacent_band_midpoint_returns_none_when_no_band_below():
    from portfolio import risk_bands
    # already in the bottom band (Conservative, 0-20) -> no "down" variant
    assert risk_bands.adjacent_band_midpoint(10, "down") is None
    assert risk_bands.adjacent_band_midpoint(0, "down") is None


def test_adjacent_band_midpoint_rejects_invalid_direction():
    from portfolio import risk_bands
    with pytest.raises(ValueError, match="direction"):
        risk_bands.adjacent_band_midpoint(50, "sideways")


def test_label_for_score_rejects_out_of_range_score():
    from portfolio import risk_bands
    with pytest.raises(ValueError, match="score"):
        risk_bands.label_for_score(101.0)
    with pytest.raises(ValueError, match="score"):
        risk_bands.label_for_score(-1.0)


def test_adjacent_band_midpoint_still_works_from_edge_bands_toward_the_middle():
    from portfolio import risk_bands
    # bottom band going "up" and top band going "down" must both work fine
    assert risk_bands.adjacent_band_midpoint(10, "up") == pytest.approx(30.0)   # Moderately Conservative midpoint
    assert risk_bands.adjacent_band_midpoint(90, "down") == pytest.approx(70.0)  # Moderately Aggressive midpoint
