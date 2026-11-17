"""Forecast versioning (phase-3.md §3d): material-change rules and the code re-weighting."""

from __future__ import annotations

from statistics import NormalDist
from typing import Any

import pytest
from runtime_samples import T0

from harness.core.models import Forecast
from harness.runtime.forecasting import material_change

Z80 = NormalDist().inv_cdf(0.9)


def fc(
    status: str = "estimated", mean: float | None = 0.0, sd: float = 0.01, **kw: Any
) -> Forecast:
    nums: dict[str, Any] = {}
    if status == "estimated":
        assert mean is not None
        nums = dict(mean=mean, ci_low=mean - Z80 * sd, ci_high=mean + Z80 * sd, ci_level=0.8)
    return Forecast(
        id="fct_tgt_a",
        created_at=T0,
        scenario_id="scn_test",
        as_of=T0,
        target_id="tgt_a",
        status=status,  # type: ignore[arg-type]
        **nums,
        **kw,
    )


def test_first_version_is_initial() -> None:
    m = material_change(None, fc(mean=0.02), 0.5)
    assert m.kind == "initial" and not m.material and m.reasons == ["first forecast version"]


def test_mean_shift_is_measured_in_the_old_sd() -> None:
    old = fc(mean=0.010, sd=0.010)
    just_below = material_change(old, fc(mean=0.0149, sd=0.02), 0.5)
    assert just_below.kind == "minor" and just_below.reasons == []
    above = material_change(old, fc(mean=0.0151, sd=0.02), 0.5)
    assert above.material and above.reasons == ["mean moved 0.51 sd (threshold 0.5)"]
    down = material_change(old, fc(mean=0.0040, sd=0.01), 0.5)
    assert down.material and down.reasons == ["mean moved -0.60 sd (threshold 0.5)"]


def test_threshold_comes_from_the_caller() -> None:
    old, new = fc(mean=0.05, sd=0.01), fc(mean=0.058, sd=0.01)  # far from zero
    assert material_change(old, new, 0.5).material
    assert not material_change(old, new, 1.0).material


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("pending", "estimated"),
        ("estimated", "no_detectable_effect"),
        ("no_detectable_effect", "estimated"),
        ("no_detectable_effect", "pending"),
    ],
)
def test_a_status_change_is_material(a: str, b: str) -> None:
    m = material_change(fc(a, mean=0.01), fc(b, mean=0.01), 0.5)
    assert m.material and m.reasons == [f"status {a} -> {b}"]


def test_same_null_status_is_not_material() -> None:
    m = material_change(fc("no_detectable_effect"), fc("no_detectable_effect"), 0.5)
    assert m.kind == "minor" and m.reasons == []


def test_zero_entering_or_leaving_the_interval_is_material() -> None:
    old = fc(mean=0.010, sd=0.010)  # 80% interval ~ [-0.0028, 0.0228]: contains zero
    new = fc(mean=0.013, sd=0.005)  # [0.0066, 0.0194]: excludes zero; mean moved 0.3 sd
    m = material_change(old, new, 0.5)
    assert m.material and m.reasons == ["interval now excludes zero"]
    back = material_change(new, old, 5.0)
    assert back.reasons == ["interval now contains zero"]


def test_a_zero_width_old_interval() -> None:
    old = fc(mean=0.01, sd=0.0)
    assert material_change(old, fc(mean=0.01, sd=0.0), 0.5).kind == "minor"
    m = material_change(old, fc(mean=0.011, sd=0.0), 0.5)
    assert m.material and m.reasons == ["mean moved with a zero-width interval before"]


def test_reasons_combine() -> None:
    old = fc(mean=0.010, sd=0.010)
    new = fc(mean=-0.020, sd=0.002)
    assert material_change(old, new, 0.5).reasons == [
        "mean moved -3.00 sd (threshold 0.5)",
        "interval now excludes zero",
    ]
