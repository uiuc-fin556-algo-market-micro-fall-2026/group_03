"""attribute(): design §9's three-condition rule on simulated series (phase-4.md §4b, 4f).

beta in return per 1.00 change in probability (100 points); dp in probability. Since 4f the
placebo is a circular time-shift of the whole sample and every driver is in one regression.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from harness.quant.align import BETA_UNITS
from harness.quant.attribution import attribute

N = 700
JUMPS = [100, 220, 340, 460, 580]
KW = dict(min_move_pts=5.0, alpha=0.05, confound_factor_sd=3.0, placebo_n=199, seed=1)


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
    assert a.beta_units == BETA_UNITS and a.se_method == "hac_hc3"
    assert a.placebo_method == "circular_shift" and a.placebo_real == pytest.approx(a.t)
    assert a.placebo_p is not None and a.placebo_p < 0.05 and a.placebo_n == 199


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


def test_a_reaction_only_a_bar_later_is_not_attributed() -> None:
    # beta 0 at the bar: a lagged reaction is not a contemporaneous effect (4f: the shifted
    # placebo tests the same alignment as the regression, so both conditions see no effect)
    r, dp, f = world(beta=0.0, lag_jump_reaction=0.01, seed=5)
    a = attribute(r, dp, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert not a.passed and "residual_significant" in a.failed


def test_a_confounded_move_is_excluded_and_listed() -> None:
    r, dp, f = world(shock_at=JUMPS[2])
    a = attribute(r, dp, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert [x.ts for x in a.excluded] == [dp.index[JUMPS[2]]]
    assert a.n == N - 1


def test_too_little_data_or_too_few_shifts_is_insufficient() -> None:
    r, dp, f = world()
    tiny = attribute(r.iloc[:4], dp.iloc[:4], f.iloc[:4], move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert tiny.status == "insufficient_data" and tiny.beta is None and "rows" in (tiny.note or "")
    few = attribute(r.iloc[:25], dp.iloc[:25], f.iloc[:25], move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert few.status == "insufficient_data" and few.beta is not None
    assert "eligible shifts" in (few.note or "")
    assert few.conditions["residual_significant"] is None


def two_drivers(seed: int) -> tuple[pd.Series, pd.Series, pd.Series, pd.DataFrame]:
    """D1 has the effect; D2 has none but shares D1's jumps (like House and Senate)."""
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2026-01-05 14:30", periods=N, freq="h", tz="UTC")
    d1 = rng.normal(0, 0.01, N)
    d1[JUMPS] = 0.10 * rng.choice([-1.0, 1.0], len(JUMPS))
    d2 = 0.8 * d1 + rng.normal(0, 0.008, N)
    f = pd.DataFrame({"MKT": rng.normal(0, 0.003, N), "RATES": rng.normal(0, 0.003, N)}, index=ts)
    r = 0.06 * d1 + 0.8 * f["MKT"].to_numpy() + rng.normal(0, 0.002, N)
    return pd.Series(r, index=ts), pd.Series(d1, index=ts), pd.Series(d2, index=ts), f


def test_the_other_drivers_are_controls_so_a_correlated_driver_does_not_take_the_effect() -> None:
    r, d1, d2, f = two_drivers(11)
    alone = attribute(r, d2, f, move_pts=10.0, **KW)  # type: ignore[arg-type]
    assert alone.beta is not None and alone.beta > 0.03  # absorbs D1's effect (4e's leakage)
    joint = attribute(r, d2, f, move_pts=10.0, controls=d1.rename("D1").to_frame(), **KW)  # type: ignore[arg-type]
    assert joint.beta is not None and joint.se is not None
    assert abs(joint.beta) < 2.5 * joint.se and not joint.passed
    assert joint.controls == ["D1"] and joint.control_betas["D1"] > 0.03  # D1 keeps its effect
    own = attribute(r, d1, f, move_pts=10.0, controls=d2.rename("D2").to_frame(), **KW)  # type: ignore[arg-type]
    assert own.passed and abs(own.beta - 0.06) < 3 * own.se  # type: ignore[operator]


def test_a_confounded_bar_of_any_driver_is_excluded() -> None:
    r, d1, d2, f = two_drivers(12)
    f = f.copy()
    f.iloc[JUMPS[1], 0] = 0.04  # a factor shock in the bar of a D1 (and so D2) jump
    a = attribute(r, d2, f, move_pts=10.0, controls=d1.rename("D1").to_frame(), **KW)  # type: ignore[arg-type]
    assert d1.index[JUMPS[1]] in [x.ts for x in a.excluded] and a.n == N - len(a.excluded)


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


# ------------------------------------------------------------------ 7c v2: the opening pass


def test_waive_move_passes_on_the_other_two_conditions_and_still_records_the_move() -> None:
    r, dp, f = world()
    strict = attribute(r, dp, f, move_pts=0.0, **KW)  # type: ignore[arg-type]
    waived = attribute(r, dp, f, move_pts=0.0, waive_move=True, **KW)  # type: ignore[arg-type]
    assert strict.status == "no_detectable_market_evidence"
    assert strict.failed == ["move_past_threshold"]
    assert waived.status == "passed" and waived.failed == []
    assert waived.conditions["move_past_threshold"] is False
    assert (waived.beta, waived.p_value, waived.placebo_p) == (
        strict.beta,
        strict.p_value,
        strict.placebo_p,
    )


def test_waive_move_does_not_loosen_the_statistical_tests() -> None:
    r, dp, f = world(beta=0.0)
    a = attribute(r, dp, f, move_pts=0.0, waive_move=True, **KW)  # type: ignore[arg-type]
    assert a.status == "no_detectable_market_evidence"
    assert "move_past_threshold" not in a.failed and a.failed
