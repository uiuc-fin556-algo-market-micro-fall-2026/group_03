"""Monte Carlo forecast intervals (phase-4.md §4c; design §9 step 1)."""

from __future__ import annotations

import numpy as np
import pytest

from harness.quant.aggregate import Cell, driver_mixture
from harness.quant.band import ProbabilityBand, band_sd
from harness.quant.joint import GaussianCopula, IndependentOutcomes
from harness.quant.montecarlo import LEVELS, DriverDraw, mc_seed, simulate


def dd(cid: str, p: float, sd: float, m: tuple[float, float], s: tuple[float, float]) -> DriverDraw:
    return DriverDraw(
        band=ProbabilityBand(cid, p=p, sd=sd),
        mean=np.array(m),
        cov=np.diag(np.array(s) ** 2),
    )


DRIVERS = [
    dd("A", 0.4, 0.0, (-0.03, 0.01), (0.01, 0.005)),
    dd("B", 0.7, 0.0, (0.02, 0.0), (0.004, 0.002)),
]


def test_reproducible_with_a_seed() -> None:
    a = simulate(DRIVERS, IndependentOutcomes(), n=5000, seed=7)
    b = simulate(DRIVERS, IndependentOutcomes(), n=5000, seed=7)
    c = simulate(DRIVERS, IndependentOutcomes(), n=5000, seed=8)
    assert a == b
    assert a.mean != c.mean


def test_reports_mean_sd_and_the_50_80_95_intervals() -> None:
    r = simulate(DRIVERS, IndependentOutcomes(), n=5000, seed=1)
    assert LEVELS == (0.5, 0.8, 0.95)
    assert [i.level for i in r.intervals] == [0.5, 0.8, 0.95]
    widths = [i.high - i.low for i in r.intervals]
    assert widths == sorted(widths)
    assert r.n == 5000 and r.seed == 1


def test_matches_the_phase_2_mixture_without_band_or_dependence() -> None:
    mean = var = 0.0
    for d in DRIVERS:
        yes = Cell("y", "t", "estimated", mean=d.mean[0], sd=float(np.sqrt(d.cov[0, 0])))
        no = Cell("n", "t", "estimated", mean=d.mean[1], sd=float(np.sqrt(d.cov[1, 1])))
        mix = driver_mixture(d.band.p, yes, no)
        assert mix is not None
        mean += mix[0]
        var += mix[1]
    r = simulate(DRIVERS, IndependentOutcomes(), n=200_000, seed=3)
    assert r.mean == pytest.approx(mean, abs=2e-4)
    assert r.sd == pytest.approx(var**0.5, rel=0.01)


def _band_widths(level: float) -> list[float]:
    def width(spread: float) -> float:
        d = dd("A", 0.08, band_sd(0.08, spread, [], 0.1), (-0.05, 0.0), (0.003, 0.003))
        i = simulate([d], IndependentOutcomes(), n=50_000, seed=5).interval(level)
        return i.high - i.low

    return [width(s) for s in (0.0, 0.04, 0.08, 0.12)]


def test_the_interval_widens_as_the_spread_widens() -> None:
    # p = 0.08: the 80% interval's lower end sits where the band moves outcome weight
    w = _band_widths(0.8)
    assert all(b >= a - 1e-4 for a, b in zip(w, w[1:], strict=False)), w  # MC noise only
    assert w[-1] > 1.3 * w[0], w


def test_a_wider_band_never_narrows_the_interval() -> None:
    # at 95% both outcomes are already inside, so the band changes little, but never narrows it
    w = _band_widths(0.95)
    assert all(b >= a - 1e-4 for a, b in zip(w, w[1:], strict=False)), w


def test_a_null_driver_adds_nothing() -> None:
    null = DriverDraw(ProbabilityBand("N", p=0.5, sd=0.05), np.zeros(2), np.zeros((2, 2)))
    a = simulate([DRIVERS[0]], IndependentOutcomes(), n=4000, seed=2)
    b = simulate([DRIVERS[0], null], IndependentOutcomes(), n=4000, seed=2)
    assert b.mean == pytest.approx(a.mean, abs=3e-3)


def test_a_positive_copula_widens_the_sum_of_same_sign_effects() -> None:
    same = [
        dd("A", 0.5, 0.0, (0.03, 0.0), (0.001, 0.001)),
        dd("B", 0.5, 0.0, (0.03, 0.0), (0.001, 0.001)),
    ]
    ind = simulate(same, IndependentOutcomes(), n=50_000, seed=1)
    cop = simulate(same, GaussianCopula(np.array([[1, 0.9], [0.9, 1]])), n=50_000, seed=1)
    assert cop.sd > ind.sd * 1.2
    assert cop.mean == pytest.approx(ind.mean, abs=1e-3)


def test_the_seed_is_stable_across_processes() -> None:
    assert mc_seed("scn_x", "2026-10-01T00:00:00+00:00", "tgt_A") == mc_seed(
        "scn_x", "2026-10-01T00:00:00+00:00", "tgt_A"
    )
    assert mc_seed("scn_x", "a") != mc_seed("scn_x", "b")
