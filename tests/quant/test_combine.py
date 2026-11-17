"""Precision-weighted combination of the research prior with market evidence (phase-4.md §4c)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from harness.quant.combine import (
    CELL_UNITS,
    GAP_UNITS,
    CellPrior,
    combine_driver,
    gap_update,
)

finite = st.floats(-0.5, 0.5, allow_nan=False)
pos = st.floats(1e-3, 0.5, allow_nan=False)


def research(mean: float, sd: float) -> CellPrior:
    return CellPrior(mean=mean, sd=sd, origin="research")


def test_units_are_written_out() -> None:
    assert "1.00 change in probability" in GAP_UNITS
    assert "just before the outcome is known" in CELL_UNITS


@given(finite, pos, finite, pos, finite, pos)
def test_the_gap_follows_design_section_9_formula(
    my: float, sy: float, mn: float, sn: float, beta: float, se: float
) -> None:
    post = gap_update(np.array([my, mn]), np.diag([sy**2, sn**2]), beta=beta, se=se)
    prior_gap, prior_var = my - mn, sy**2 + sn**2
    expect = (prior_gap / prior_var + beta / se**2) / (1 / prior_var + 1 / se**2)
    assert post.gap_mean == pytest.approx(expect, abs=1e-12)
    assert post.gap_sd == pytest.approx(math.sqrt(1 / (1 / prior_var + 1 / se**2)), rel=1e-9)
    assert post.mean[0] - post.mean[1] == pytest.approx(post.gap_mean, abs=1e-12)


def test_a_noisy_beta_barely_moves_the_prior() -> None:
    r = combine_driver(research(-0.02, 0.01), research(0.0, 0.01), beta=0.10, se=1.0)
    assert r.method == "research_and_market"
    assert r.gap_mean == pytest.approx(-0.02, abs=1e-3)
    assert r.market_weight < 0.001


def test_a_precise_beta_moves_it_a_lot() -> None:
    r = combine_driver(research(-0.02, 0.01), research(0.0, 0.01), beta=-0.08, se=0.001)
    assert r.gap_mean == pytest.approx(-0.08, abs=2e-3)
    assert r.market_weight > 0.99
    assert r.gap_sd < 0.0011


def test_no_market_evidence_returns_the_prior() -> None:
    r = combine_driver(research(-0.02, 0.01), research(0.005, 0.02), beta=None, se=None)
    assert r.method == "research"
    assert r.mean.tolist() == [-0.02, 0.005]
    assert r.cov.tolist() == [[0.01**2, 0.0], [0.0, 0.02**2]]
    assert r.market_weight == 0.0


def test_the_less_certain_cell_moves_more_and_cells_become_correlated() -> None:
    r = combine_driver(research(0.0, 0.03), research(0.0, 0.01), beta=-0.05, se=0.01)
    moved_yes, moved_no = abs(r.mean[0]), abs(r.mean[1])
    assert moved_yes > 3 * moved_no
    assert r.cov[0, 1] > 0  # learning the gap ties the two levels together
    assert np.all(np.linalg.eigvalsh(r.cov) >= -1e-15)


def test_a_null_or_missing_cell_gets_the_wide_neutral_prior_and_is_market_led() -> None:
    neutral = CellPrior.neutral(0.10)
    assert neutral.mean == 0.0 and neutral.sd == 0.10 and neutral.origin == "neutral"
    r = combine_driver(neutral, research(0.01, 0.01), beta=-0.06, se=0.01)
    assert r.method == "market_led"
    # almost all of the gap goes into the uncertain (neutral) yes cell
    assert r.mean[0] == pytest.approx(0.01 - 0.06, abs=3e-3)


def test_the_minimum_prior_width_only_widens_research_cells() -> None:
    narrow = research(-0.01, 0.002)
    r = combine_driver(narrow, research(0.0, 0.002), beta=-0.08, se=0.02, min_prior_sd=0.02)
    assert r.prior_sd.tolist() == [0.02, 0.02]
    r2 = combine_driver(
        CellPrior.neutral(0.10), research(0.0, 0.002), beta=-0.08, se=0.02, min_prior_sd=0.02
    )
    assert r2.prior_sd.tolist() == [0.10, 0.02]


def test_a_null_cell_without_market_evidence_cannot_be_combined() -> None:
    with pytest.raises(ValueError, match="neutral"):
        combine_driver(CellPrior.neutral(0.1), research(0.0, 0.01), beta=None, se=None)
