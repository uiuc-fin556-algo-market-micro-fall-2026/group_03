"""factor_regression and event_study on simulated series with known answers (phase-4.md §4a).

β is in BETA_UNITS: return per 1.00 change in probability (100 points).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from harness.quant.align import BETA_UNITS
from harness.quant.event_study import event_study
from harness.quant.regression import InsufficientData, factor_regression, newey_west_lags

N = 1500


def frame(
    n: int = N, *, seed: int = 0, phi: float = 0.0, beta: float = 0.05
) -> tuple[pd.Series, pd.Series, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2026-01-05 14:30", periods=n, freq="h", tz="UTC")

    def ar1(sd: float) -> np.ndarray:
        x = np.zeros(n)
        e = rng.normal(0, sd, n)
        for i in range(n):
            x[i] = (phi * x[i - 1] if i else 0.0) + e[i]
        return x

    dp = ar1(0.02)
    f = pd.DataFrame({"MKT": rng.normal(0, 0.005, n), "RATES": rng.normal(0, 0.005, n)}, index=ts)
    eps = ar1(0.002)
    r = beta * dp + 0.8 * f["MKT"].to_numpy() - 0.3 * f["RATES"].to_numpy() + eps
    return pd.Series(r, index=ts), pd.Series(dp, index=ts), f


def test_recovers_beta_and_loadings_with_the_expected_se() -> None:
    r, dp, f = frame()
    res = factor_regression(r, dp, f)
    assert abs(res.beta - 0.05) < 3 * res.se
    assert res.se == pytest.approx(0.002 / (0.02 * np.sqrt(N)), rel=0.2)
    assert abs(res.loadings["MKT"] - 0.8) < 3 * res.loading_se["MKT"]
    assert abs(res.loadings["RATES"] + 0.3) < 3 * res.loading_se["RATES"]
    assert res.n == N and res.t == pytest.approx(res.beta / res.se) and res.p_value < 1e-6
    assert res.beta_units == BETA_UNITS and len(res.residuals) == N
    assert res.hac_lags == newey_west_lags(N)


def test_a_zero_beta_is_not_significant() -> None:
    r, dp, f = frame(beta=0.0, seed=3)
    assert factor_regression(r, dp, f).p_value > 0.01


def test_hac_se_is_larger_than_ols_under_autocorrelation() -> None:
    r, dp, f = frame(phi=0.8, seed=2)
    hac = factor_regression(r, dp, f)
    plain = factor_regression(r, dp, f, hac_lags=0)
    assert hac.se > 1.3 * plain.se and plain.hac_lags == 0


def test_excluded_rows_are_dropped_and_rows_align_on_time() -> None:
    r, dp, f = frame(n=300)
    exclude = pd.Series(False, index=r.index)
    exclude.iloc[:50] = True
    res = factor_regression(r.iloc[10:], dp, f, exclude=exclude)
    assert res.n == 250  # 290 overlapping rows minus the 40 excluded among them
    assert res.excluded == 40


def test_the_summary_is_json_and_labels_units() -> None:
    import json

    r, dp, f = frame(n=200)
    s = factor_regression(r, dp, f).summary()
    assert json.loads(json.dumps(s)) == s and "residuals" not in s
    assert s["beta_units"] == BETA_UNITS


def test_too_few_rows_is_an_error() -> None:
    r, dp, f = frame(n=5)
    with pytest.raises(InsufficientData, match="rows"):
        factor_regression(r, dp, f)


def test_newey_west_rule() -> None:
    assert newey_west_lags(100) == 4 and newey_west_lags(1500) == 7 and newey_west_lags(1) == 0


# ------------------------------------------------------------------ event study


def returns_with_event(
    jump: float, *, seed: int = 5
) -> tuple[pd.Series, pd.DataFrame, pd.Timestamp]:
    r, _, f = frame(n=200, seed=seed, beta=0.0)
    event = r.index[150]
    r = r.copy()
    r.iloc[150] += jump
    return r, f, event


def test_event_study_finds_an_injected_abnormal_return() -> None:
    r, f, event = returns_with_event(0.02)
    res = event_study(r, f, event, estimation_bars=70, event_bars=3)
    assert res.car == pytest.approx(0.02, abs=4 * res.se) and res.p_value < 0.001
    assert res.n_estimation == 70 and len(res.abnormal) == 3
    assert res.event_start == event and res.estimation_end < res.event_start


def test_event_study_without_an_event_finds_nothing() -> None:
    r, f, event = returns_with_event(0.0, seed=6)
    assert event_study(r, f, event).p_value > 0.01


def test_event_study_needs_enough_history() -> None:
    r, f, _ = returns_with_event(0.0)
    with pytest.raises(InsufficientData, match="estimation"):
        event_study(r, f, r.index[20], estimation_bars=70)


def test_leverage_adjusted_hac_is_the_default_and_wider_on_jump_bars() -> None:
    """A few huge dp bars (debate jumps) have high leverage; plain HAC understates their weight."""
    r, dp, f = frame(n=300, seed=8)  # few bars: each jump bar has leverage h of about 0.1
    dp = dp.copy()
    rng = np.random.default_rng(8)
    jumps = rng.choice(len(dp), 6, replace=False)
    dp.iloc[jumps] = 0.25 * np.sign(rng.normal(size=6))
    r = (
        0.05 * dp
        + 0.8 * f["MKT"]
        - 0.3 * f["RATES"]
        + rng.normal(0, 0.002, len(dp)) * (1 + 20 * (dp.abs() > 0.2))
    )
    default = factor_regression(r, dp, f)
    plain = factor_regression(r, dp, f, se_method="hac")
    assert default.se_method == "hac_hc3" and plain.se_method == "hac"
    assert default.beta == pytest.approx(plain.beta)  # same estimate, different se
    assert default.se > 1.1 * plain.se
    assert default.summary()["se_method"] == "hac_hc3"
