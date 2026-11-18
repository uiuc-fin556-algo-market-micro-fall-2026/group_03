"""Probability band (phase-4.md §4c; design §9 step 1)."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from harness.quant.band import PROBABILITY_UNITS, ProbabilityBand, band_sd, sample_band


def test_units() -> None:
    assert "0-1" in PROBABILITY_UNITS


def test_sd_combines_half_spread_and_cross_venue_gap() -> None:
    assert band_sd(0.5, spread=0.04, other_venue_ps=[], fallback_spread=0.1) == pytest.approx(0.02)
    assert band_sd(0.5, spread=0.04, other_venue_ps=[0.53], fallback_spread=0.1) == pytest.approx(
        (0.02**2 + 0.03**2) ** 0.5
    )
    # the largest gap counts
    assert band_sd(0.5, spread=0.0, other_venue_ps=[0.49, 0.56], fallback_spread=0.1) == (
        pytest.approx(0.06)
    )


def test_an_empty_book_uses_the_fallback_spread() -> None:
    assert band_sd(0.5, spread=None, other_venue_ps=[], fallback_spread=0.1) == pytest.approx(0.05)


@pytest.mark.parametrize("spread", [0.01, 0.04, 0.10])
def test_the_band_widens_as_the_spread_widens(spread: float) -> None:
    def width(s: float) -> float:
        b = ProbabilityBand("C", p=0.4, sd=band_sd(0.4, s, [], 0.1))
        d = sample_band(b, 20_000, np.random.default_rng(1))
        return float(np.quantile(d, 0.9) - np.quantile(d, 0.1))

    assert width(spread * 2) > width(spread) * 1.5


def test_a_resolved_or_exact_probability_has_no_band() -> None:
    rng = np.random.default_rng(0)
    for p in (0.0, 1.0):
        assert set(sample_band(ProbabilityBand("C", p=p, sd=0.05), 100, rng)) == {p}
    assert set(sample_band(ProbabilityBand("C", p=0.3, sd=0.0), 100, rng)) == {0.3}


@given(st.floats(0.001, 0.999), st.floats(0.0, 0.3))
def test_draws_stay_inside_zero_one_and_centre_near_p(p: float, sd: float) -> None:
    d = sample_band(ProbabilityBand("C", p=p, sd=sd), 4000, np.random.default_rng(3))
    assert np.all((d > 0) & (d < 1))
    assert abs(float(np.median(d)) - p) < 0.02 + sd


def test_draws_have_about_the_stated_sd_for_a_narrow_band() -> None:
    d = sample_band(ProbabilityBand("C", p=0.5, sd=0.02), 50_000, np.random.default_rng(5))
    assert float(d.std()) == pytest.approx(0.02, rel=0.05)


def test_a_fixed_outcome_with_a_band_keeps_the_random_stream_aligned() -> None:
    """Session 5d: p = 1 or 0 with sd > 0 (a what-if pick) draws and discards its normals, so
    every later random number is the one the open band would have left; sd = 0 draws none."""
    n = 50
    for p in (1.0, 0.0):
        fixed, open_ = np.random.default_rng(3), np.random.default_rng(3)
        assert (sample_band(ProbabilityBand("C", p, 0.05), n, fixed) == p).all()
        sample_band(ProbabilityBand("C", 0.4, 0.05), n, open_)
        assert fixed.random() == open_.random()
    untouched, fresh = np.random.default_rng(3), np.random.default_rng(3)
    sample_band(ProbabilityBand("C", 1.0, 0.0), n, untouched)  # resolved: no band, no draws
    assert untouched.random() == fresh.random()
