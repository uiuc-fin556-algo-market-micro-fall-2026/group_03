"""attribute(): design §9's three-condition rule on simulated series (phase-4.md §4b).

beta in return per 1.00 change in probability (100 points); dp in probability.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from harness.quant.align import BETA_UNITS
from harness.quant.attribution import attribute

N = 700
JUMPS = [100, 220, 340, 460, 580]
KW = dict(
    min_move_pts=5.0, alpha=0.05, confound_factor_sd=3.0, window_bars=3, placebo_n=199, seed=1
)


def world(
    beta: float = 0.05,
    *,
    seed: int = 0,
    react_at_jumps: bool = True,
    lag_jump_reaction: float = 0.0,
    shock_at: int | None = None,
) -> tuple[pd.Series, pd.Series, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2026-01-05 14:30", periods=N, freq="h", tz="UTC")
    dp = rng.normal(0, 0.01, N)
    signs = rng.choice([-1.0, 1.0], len(JUMPS))
    dp[JUMPS] = 0.10 * signs
    f = pd.DataFrame({"MKT": rng.normal(0, 0.003, N), "RATES": rng.normal(0, 0.003, N)}, index=ts)
    if shock_at is not None:
        f.iloc[shock_at, 0] = 0.04
    r = beta * dp + 0.8 * f["MKT"].to_numpy() + rng.normal(0, 0.002, N)
    if not react_at_jumps:
        r[JUMPS] -= beta * dp[JUMPS]
    if lag_jump_reaction:
        for j, s in zip(JUMPS, signs, strict=True):
            r[j + 1] += lag_jump_reaction * s
    return pd.Series(r, index=ts), pd.Series(dp, index=ts), f


def test_all_three_conditions_pass() -> None:
    r, dp, f = world()
    a = attribute(r, dp, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert a.status == "passed" and a.failed == [] and a.passed
    assert a.conditions == {
        "move_past_threshold": True,
        "residual_significant": True,
        "placebo_clear": True,
    }
    assert abs(a.beta - 0.05) < 3 * a.se  # type: ignore[operator]
    assert a.n_windows == len(JUMPS) and a.beta_units == BETA_UNITS and a.se_method == "hac_hc3"
    assert a.placebo_p is not None and a.placebo_p < 0.05


def test_a_small_trigger_move_fails_the_first_condition() -> None:
    r, dp, f = world()
    a = attribute(r, dp, f, move_pts=2.0, **KW)  # type: ignore[arg-type]
    assert a.status == "no_detectable_market_evidence" and a.failed == ["move_past_threshold"]
    assert a.beta is not None  # kept as a diagnostic


def test_no_effect_fails_the_residual_and_the_placebo() -> None:
    r, dp, f = world(beta=0.0, seed=3)
    a = attribute(r, dp, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert a.status == "no_detectable_market_evidence"
    assert "residual_significant" in a.failed and "placebo_clear" in a.failed


def test_a_significant_beta_without_a_reaction_at_the_moves_fails_the_placebo() -> None:
    r, dp, f = world(beta=0.2, react_at_jumps=False, seed=4)
    a = attribute(r, dp, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert a.conditions["residual_significant"] is True
    assert a.failed == ["placebo_clear"]


def test_a_reaction_only_a_bar_later_fails_the_residual_condition() -> None:
    r, dp, f = world(beta=0.0, lag_jump_reaction=0.01, seed=5)
    a = attribute(r, dp, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert a.conditions["placebo_clear"] is True
    assert a.failed == ["residual_significant"]


def test_a_confounded_move_is_excluded_and_listed() -> None:
    r, dp, f = world(shock_at=JUMPS[2])
    a = attribute(r, dp, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert [x.ts for x in a.excluded] == [dp.index[JUMPS[2]]]
    assert a.n_windows == len(JUMPS) - 1 and dp.index[JUMPS[2]] not in a.window_starts
    assert a.n == N - 1


def test_too_little_data_or_no_window_is_insufficient() -> None:
    r, dp, f = world()
    tiny = attribute(r.iloc[:4], dp.iloc[:4], f.iloc[:4], move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert tiny.status == "insufficient_data" and tiny.beta is None and "rows" in (tiny.note or "")
    calm = dp.clip(-0.02, 0.02)
    none = attribute(r, calm, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert none.status == "insufficient_data" and none.beta is not None
    assert "no non-confounded bar" in (none.note or "")
    assert none.conditions["residual_significant"] is None


def test_attribution_is_seeded_and_json() -> None:
    import json

    r, dp, f = world()
    a = attribute(r, dp, f, move_pts=10.0, **KW).summary()  # type: ignore[arg-type]
    b = attribute(r, dp, f, move_pts=10.0, **KW).summary()  # type: ignore[arg-type]
    assert a == b and json.loads(json.dumps(a)) == a and a["beta_units"] == BETA_UNITS


@pytest.mark.parametrize("move", [-10.0, 10.0])
def test_the_move_threshold_uses_the_size_not_the_sign(move: float) -> None:
    r, dp, f = world()
    assert attribute(r, dp, f, move_pts=move, **KW).conditions["move_past_threshold"]  # type: ignore[arg-type]
