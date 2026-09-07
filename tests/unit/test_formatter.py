"""Unit tests for ai/formatter.py."""
from ai import formatter


def _row(**overrides):
    row = {
        "ticker": "NVDA", "sector": "Technology", "sector_rank": 2,
        "above_50ma": 1, "above_200ma": 1, "ma_alignment": 1,
        "rsi": 62.34, "macd_signal": "bullish", "rs_vs_sector": 1.087,
        "ev_ebitda_ttm": 45.2, "revenue_growth_ttm": 0.62,
    }
    row.update(overrides)
    return row


def test_build_payload_shapes_and_rounds_fields():
    payload = formatter.build_payload(_row())
    assert payload == {
        "ticker": "NVDA", "sector": "Technology", "sector_rank": 2,
        "above_50ma": True, "above_200ma": True, "ma_alignment": True,
        "rsi": 62.3, "macd_signal": "bullish", "rs_vs_sector": 1.087,
        "ev_ebitda_ttm": 45.2, "revenue_growth_ttm": 0.62,
    }


def test_build_payload_handles_missing_optional_fields():
    payload = formatter.build_payload(_row(rsi=None, rs_vs_sector=None, ev_ebitda_ttm=None))
    assert payload["rsi"] is None
    assert payload["rs_vs_sector"] is None
    assert payload["ev_ebitda_ttm"] is None


def test_compute_hash_deterministic_regardless_of_field_order():
    payload_a = formatter.build_payload(_row())
    payload_b = dict(reversed(list(payload_a.items())))
    assert formatter.compute_hash(payload_a) == formatter.compute_hash(payload_b)


def test_compute_hash_changes_when_a_hashed_field_changes():
    base = formatter.compute_hash(formatter.build_payload(_row()))
    changed = formatter.compute_hash(formatter.build_payload(_row(rsi=70.0)))
    assert base != changed


def test_compute_hash_ignores_sector_field_per_adr06():
    """ADR-06's hash field list has sector_rank, not sector — sector is
    static classification metadata, not a signal; including it would bust
    the theses cache on a GICS reclassification with zero signal change."""
    base = formatter.compute_hash(formatter.build_payload(_row()))
    changed = formatter.compute_hash(formatter.build_payload(_row(sector="Financials")))
    assert base == changed
