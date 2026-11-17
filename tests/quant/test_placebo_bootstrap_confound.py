"""placebo_test, bootstrap_ci and flag_confounded with known answers (phase-4.md §4a)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from harness.quant.bootstrap import bootstrap_ci, default_block_len
from harness.quant.confound import flag_confounded, robust_sd
from harness.quant.placebo import placebo_test
from harness.quant.regression import InsufficientData

# ------------------------------------------------------------------ placebo


def series_with_events(effect: float, *, seed: int = 0) -> tuple[np.ndarray, list[tuple[int, int]]]:
    rng = np.random.default_rng(seed)
    y = rng.normal(0, 1, 2000)
    events = [(300, 305), (900, 905), (1500, 1505)]
    for s, e in events:
        y[s:e] += effect
    return y, events


def mean_over(y: np.ndarray, seen: list[list[tuple[int, int]]] | None = None):  # type: ignore[no-untyped-def]
    def est(windows: list[tuple[int, int]]) -> float:
        if seen is not None:
            seen.append(list(windows))
        return float(np.mean(np.concatenate([y[s:e] for s, e in windows])))

    return est


def test_a_real_effect_has_a_small_placebo_p() -> None:
    y, events = series_with_events(2.0)
    res = placebo_test(len(y), mean_over(y), events, n=199, seed=1)
    assert res.real == pytest.approx(np.mean([y[s:e] for s, e in events]))
    assert res.p_value == pytest.approx(1 / 200) and len(res.placebo) == 199


def test_a_null_effect_has_a_large_placebo_p() -> None:
    y, events = series_with_events(0.0, seed=2)
    assert placebo_test(len(y), mean_over(y), events, n=199, seed=1).p_value > 0.05


def test_placebo_is_seeded_and_windows_avoid_events_and_exclusions() -> None:
    y, events = series_with_events(0.0)
    seen: list[list[tuple[int, int]]] = []
    exclude = list(range(1000, 1100))
    a = placebo_test(len(y), mean_over(y, seen), events, n=50, seed=7, exclude=exclude)
    b = placebo_test(len(y), mean_over(y), events, n=50, seed=7, exclude=exclude)
    assert a.placebo == b.placebo and a.p_value == b.p_value
    blocked = {i for s, e in events for i in range(s, e)} | set(exclude)
    for windows in seen[1:]:  # seen[0] is the real estimate on the event windows
        rows = [i for s, e in windows for i in range(s, e)]
        assert len(rows) == len(set(rows)) == 15  # same lengths, no overlap with each other
        assert not blocked & set(rows)


def test_placebo_needs_room_for_its_windows() -> None:
    y = np.zeros(20)
    with pytest.raises(InsufficientData, match="placebo"):
        placebo_test(20, mean_over(y), [(0, 5), (6, 11)], n=10, seed=0, exclude=range(12, 20))


# ------------------------------------------------------------------ bootstrap


def test_bootstrap_is_seeded() -> None:
    x = np.random.default_rng(0).normal(size=200)
    a = bootstrap_ci(x, np.mean, n_boot=300, level=0.8, seed=3)
    b = bootstrap_ci(x, np.mean, n_boot=300, level=0.8, seed=3)
    assert (a.low, a.high) == (b.low, b.high) and a.low < a.estimate < a.high
    assert a.block_len == default_block_len(200) == 6


def test_bootstrap_coverage_of_the_mean() -> None:
    rng = np.random.default_rng(11)
    hits = 0
    reps = 400
    for i in range(reps):
        x = rng.normal(0.0, 1.0, 100)
        ci = bootstrap_ci(x, np.mean, block_len=1, n_boot=300, level=0.8, seed=i)
        hits += ci.low <= 0.0 <= ci.high
    assert 0.74 <= hits / reps <= 0.86


def test_blocks_widen_the_interval_for_autocorrelated_series() -> None:
    rng = np.random.default_rng(4)
    x = np.zeros(600)
    for i in range(1, 600):
        x[i] = 0.7 * x[i - 1] + rng.normal()
    one = bootstrap_ci(x, np.mean, block_len=1, n_boot=500, level=0.8, seed=1)
    blocks = bootstrap_ci(x, np.mean, block_len=15, n_boot=500, level=0.8, seed=1)
    assert (blocks.high - blocks.low) > 1.5 * (one.high - one.low)


def test_bootstrap_rejects_bad_settings() -> None:
    with pytest.raises(ValueError):
        bootstrap_ci(np.zeros(10), np.mean, level=1.5, seed=0)
    with pytest.raises(InsufficientData):
        bootstrap_ci(np.zeros(1), np.mean, seed=0)


# ------------------------------------------------------------------ confounded windows


def bars(n: int = 500) -> tuple[pd.Series, pd.DataFrame]:
    rng = np.random.default_rng(9)
    ts = pd.date_range("2026-01-05 14:30", periods=n, freq="h", tz="UTC")
    dp = pd.Series(rng.normal(0, 0.005, n), index=ts)
    f = pd.DataFrame({"MKT": rng.normal(0, 0.005, n), "RATES": rng.normal(0, 0.005, n)}, index=ts)
    return dp, f


def test_a_driver_move_with_a_factor_shock_is_flagged_and_alone_neither_is() -> None:
    dp, f = bars()
    dp.iloc[100], f.iloc[100, 0] = 0.08, 0.05  # move + shock: confounded
    dp.iloc[200] = 0.08  # a move alone
    f.iloc[300, 1] = -0.05  # a shock alone
    res = flag_confounded(dp, f, min_move_pts=5.0, confound_factor_sd=3.0)
    assert [(fl.ts, fl.factor_id) for fl in res.flags] == [(dp.index[100], "MKT")]
    assert res.flags[0].z > 3.0 and res.flags[0].dp == pytest.approx(0.08)
    assert res.mask.sum() == 1 and bool(res.mask.iloc[100])


def test_the_threshold_comes_from_the_caller() -> None:
    dp, f = bars()
    dp.iloc[100], f.iloc[100, 0] = 0.08, 0.05
    assert flag_confounded(dp, f, min_move_pts=5.0, confound_factor_sd=30.0).flags == []
    assert flag_confounded(dp, f, min_move_pts=10.0, confound_factor_sd=3.0).flags == []


def test_the_robust_sd_is_not_inflated_by_the_shock() -> None:
    _, f = bars()
    base = robust_sd(f["MKT"])
    shocked = f["MKT"].copy()
    shocked.iloc[:5] = 0.2
    assert robust_sd(shocked) == pytest.approx(base, rel=0.05)
    assert float(shocked.std()) > 3 * base
