"""Forecast shape (phase-5.md §5a; docs/decisions.md "Forecast shape").

The binned Monte Carlo density and the band-widening factor. The safeguard: computing them never
changes a forecast number (mean, sd, intervals), because the bins come from the same draws and the
band-off run uses a separate generator.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pytest
from test_aggregate_bayesian import TARGET, bands, full, run

from harness.core.models import Forecast, ForecastShape
from harness.quant.band import ProbabilityBand, band_sd
from harness.quant.joint import GaussianCopula, IndependentOutcomes
from harness.quant.montecarlo import SHAPE_BINS, DriverDraw, simulate

T0 = datetime(2026, 11, 3, 12, tzinfo=UTC)


def dd(p: float, sd: float, m: tuple[float, float], s: tuple[float, float]) -> DriverDraw:
    return DriverDraw(ProbabilityBand("A", p, sd), np.array(m), np.diag(np.array(s) ** 2))


TWO = [dd(0.4, 0.05, (-0.03, 0.01), (0.01, 0.005)), dd(0.7, 0.03, (0.02, 0.0), (0.004, 0.002))]
COPULA = GaussianCopula(np.array([[1.0, 0.5], [0.5, 1.0]]))


@pytest.mark.parametrize("joint", [IndependentOutcomes(), COPULA])
def test_shape_on_never_changes_the_numbers(joint: object) -> None:
    off = simulate(TWO, joint, n=20_000, seed=11)  # type: ignore[arg-type]
    on = simulate(TWO, joint, n=20_000, seed=11, shape=True)  # type: ignore[arg-type]
    assert off.shape is None and on.shape is not None
    assert (on.mean, on.sd, on.intervals, on.n, on.seed) == (
        off.mean,
        off.sd,
        off.intervals,
        off.n,
        off.seed,
    )


def test_the_bins_integrate_to_the_mass_inside_them() -> None:
    s = simulate(TWO, IndependentOutcomes(), n=20_000, seed=3, shape=True).shape
    assert s is not None
    assert len(s.edges) == SHAPE_BINS + 1 and len(s.density) == SHAPE_BINS
    area = float(np.sum(np.array(s.density) * np.diff(s.edges)))
    assert area == pytest.approx(s.mass_in_range, abs=1e-9)
    assert 0.995 <= s.mass_in_range <= 1.0


def test_a_two_outcome_forecast_is_drawn_bimodal() -> None:
    """Far-apart, tight cells: two peaks with an empty valley, not one normal hump."""
    one = [dd(0.5, 0.0, (0.05, -0.05), (0.004, 0.004))]
    s = simulate(one, IndependentOutcomes(), n=20_000, seed=5, shape=True).shape
    assert s is not None
    centres = (np.array(s.edges[:-1]) + np.array(s.edges[1:])) / 2
    dens = np.array(s.density)
    left, right = dens[centres < 0].max(), dens[centres > 0].max()
    valley = dens[np.abs(centres) < 0.02].max()
    assert valley < 0.05 * min(left, right)


def test_shape_is_reproducible_with_a_seed() -> None:
    a = simulate(TWO, COPULA, n=5_000, seed=9, shape=True)
    b = simulate(TWO, COPULA, n=5_000, seed=9, shape=True)
    assert a == b


def test_no_band_means_no_widening() -> None:
    flat = [replace(d, band=replace(d.band, sd=0.0)) for d in TWO]
    s = simulate(flat, IndependentOutcomes(), n=20_000, seed=2, shape=True).shape
    assert s is not None and s.band_widening == pytest.approx(1.0, abs=1e-12)


def test_widening_grows_with_the_spread() -> None:
    """The setup of test_montecarlo's band test: p = 0.08, where the band moves outcome weight.

    The factor is not >= 1 by construction: in a bimodal mixture a small band can narrow a
    central interval slightly (it is reported as it is; docs/decisions.md "Forecast shape").
    """

    def widening(spread: float) -> float:
        d = [dd(0.08, band_sd(0.08, spread, [], 0.1), (-0.05, 0.0), (0.003, 0.003))]
        s = simulate(d, IndependentOutcomes(), n=50_000, seed=5, shape=True).shape
        assert s is not None and s.band_widening is not None
        return s.band_widening

    w = [widening(sp) for sp in (0.0, 0.04, 0.08, 0.12)]
    assert w[0] == pytest.approx(1.0, abs=1e-12)
    assert all(b >= a - 1e-3 for a, b in zip(w, w[1:], strict=False)), w
    assert w[-1] > 1.3, w


def test_the_aggregator_stores_the_shape_without_changing_the_numbers() -> None:
    def forecast(shape: bool) -> Forecast:
        res = run(full(), bands=bands(sd=0.05), mc_draws=10_000, shape=shape)
        return res.forecasts[0]

    on, off = forecast(True), forecast(False)
    assert off.shape is None and on.shape is not None
    assert on.shape.widening_level == on.ci_level
    assert on.model_dump(exclude={"shape"}) == off.model_dump(exclude={"shape"})


def test_shape_belongs_to_estimated_monte_carlo_forecasts_only() -> None:
    shape = ForecastShape(
        bin_edges=[0.0, 1.0], density=[1.0], mass_in_range=1.0, widening_level=0.8
    )
    with pytest.raises(ValueError, match="shape is only"):
        Forecast(
            id="fct_x",
            created_at=T0,
            scenario_id="scn_t",
            as_of=T0,
            target_id=TARGET.id,
            status="no_detectable_effect",
            method="bayesian",
            shape=shape,
        )
    with pytest.raises(ValueError, match="one value per bin"):
        ForecastShape(
            bin_edges=[0.0, 1.0], density=[1.0, 2.0], mass_in_range=1.0, widening_level=0.8
        )
    with pytest.raises(ValueError, match="increase"):
        ForecastShape(bin_edges=[1.0, 0.0], density=[1.0], mass_in_range=1.0, widening_level=0.8)


def test_a_stored_forecast_without_shape_still_loads() -> None:
    f = run(full(), mc_draws=2_000, shape=False).forecasts[0]
    body = f.model_dump(mode="json")
    body.pop("shape")  # as written before phase 5a
    loaded = Forecast.model_validate_json(json.dumps(body))
    assert loaded == f and loaded.shape is None
