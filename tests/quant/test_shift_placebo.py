"""shift_placebo(): circular time-shift placebo on a regression t (session 4f).

Known-answer tests on simulated series: the t equals factor_regression's; every placebo t equals
a direct refit on the shifted series (Frisch-Waugh-Lovell is exact); under the null the test
rejects at about its nominal rate, also with autocorrelation and heavy-tailed jump regressors;
a planted effect is found.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from harness.quant.placebo import MIN_SHIFTS, shift_placebo
from harness.quant.regression import InsufficientData, factor_regression, newey_west_lags


def ar1(rng: np.random.Generator, n: int, phi: float, sd: float) -> np.ndarray:
    e = rng.normal(0, sd, n)
    out = np.empty(n)
    out[0] = e[0]
    for i in range(1, n):
        out[i] = phi * out[i - 1] + e[i]
    return out


def jumpy(rng: np.random.Generator, n: int, k: int = 6) -> np.ndarray:
    """Small noise plus a few large moves, like hourly driver dp around debates."""
    x = rng.normal(0, 0.005, n)
    x[rng.choice(n, k, replace=False)] = rng.choice([-1.0, 1.0], k) * rng.uniform(0.05, 0.15, k)
    return x


def design(n: int, seed: int, *, beta: float = 0.0, phi: float = 0.0, heavy: bool = False) -> dict:
    rng = np.random.default_rng(seed)
    dp = jumpy(rng, n)
    other = 0.6 * dp + jumpy(rng, n)  # a correlated second driver
    f = rng.normal(0, 0.003, (n, 2))
    noise = rng.standard_t(3, n) * 0.002 if heavy else ar1(rng, n, phi, 0.002)
    y = beta * dp + 0.04 * other + f @ np.array([0.8, 0.3]) + noise
    z = np.column_stack([np.ones(n), f, other])
    return {"y": y, "x": dp, "z": z, "f": f, "other": other}


def test_t_matches_factor_regression_with_controls() -> None:
    d = design(600, 1, beta=0.05)
    n = len(d["y"])
    lags = newey_west_lags(n)
    res = shift_placebo(d["y"], d["x"], d["z"], n=50, seed=0, lags=lags)
    idx = pd.RangeIndex(n)
    controls = pd.DataFrame({"F1": d["f"][:, 0], "F2": d["f"][:, 1], "D2": d["other"]}, index=idx)
    reg = factor_regression(pd.Series(d["y"], index=idx), pd.Series(d["x"], index=idx), controls)
    assert res.beta == pytest.approx(reg.beta, rel=1e-9)
    assert res.se == pytest.approx(reg.se, rel=1e-7)
    assert res.t == pytest.approx(reg.t, rel=1e-7)


def test_each_placebo_t_equals_a_direct_refit() -> None:
    d = design(400, 2)
    n, lags = 400, newey_west_lags(400)
    res = shift_placebo(d["y"], d["x"], d["z"], n=5, seed=3, lags=lags)
    idx = pd.RangeIndex(n)
    controls = pd.DataFrame(d["z"][:, 1:], index=idx, columns=["F1", "F2", "D2"])
    rng = np.random.default_rng(3)
    shifts = np.sort(rng.choice(np.arange(2 * lags, n - 2 * lags + 1), size=5, replace=False))
    for k, t in zip(shifts, res.placebo_t, strict=True):
        reg = factor_regression(
            pd.Series(d["y"], index=idx), pd.Series(np.roll(d["x"], int(k)), index=idx), controls
        )
        assert t == pytest.approx(reg.t, rel=1e-7)


@pytest.mark.parametrize(("phi", "heavy"), [(0.0, False), (0.5, False), (0.0, True)])
def test_rejects_at_about_the_nominal_rate_under_the_null(phi: float, heavy: bool) -> None:
    rejections = []
    for seed in range(300):
        d = design(500, 100 + seed, phi=phi, heavy=heavy)
        res = shift_placebo(d["y"], d["x"], d["z"], n=199, seed=seed, lags=newey_west_lags(500))
        rejections.append(res.p_value < 0.05)
    rate = float(np.mean(rejections))
    assert 0.015 <= rate <= 0.09, rate  # nominal 5%; binomial sd over 300 seeds ~1.3%


def test_finds_a_planted_effect() -> None:
    d = design(600, 7, beta=0.05)
    res = shift_placebo(d["y"], d["x"], d["z"], n=199, seed=1, lags=newey_west_lags(600))
    assert res.p_value <= 0.01 and abs(res.beta - 0.05) < 3 * res.se


def test_shifts_respect_the_minimum_and_are_seeded() -> None:
    d = design(300, 4)
    a = shift_placebo(d["y"], d["x"], d["z"], n=50, seed=9, lags=4)
    b = shift_placebo(d["y"], d["x"], d["z"], n=50, seed=9, lags=4)
    assert a == b and a.min_shift == 8 and a.eligible == 300 - 16 + 1 and a.n == 50
    every = shift_placebo(d["y"], d["x"], d["z"], n=10_000, seed=9, lags=4)
    assert every.n == every.eligible  # fewer eligible shifts than draws: all of them


def test_too_few_rows_or_no_variation_is_insufficient() -> None:
    d = design(300, 5)
    with pytest.raises(InsufficientData, match="eligible shifts"):
        shift_placebo(d["y"][:30], d["x"][:30], d["z"][:30], n=50, seed=0, lags=4)
    with pytest.raises(InsufficientData, match="no variation"):
        shift_placebo(d["y"], d["z"][:, 3] * 2.0, d["z"], n=50, seed=0, lags=4)
    assert MIN_SHIFTS == 20
