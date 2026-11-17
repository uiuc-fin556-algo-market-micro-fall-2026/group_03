"""Forecast versioning and the changelog (phase-3.md §3d). Plain code; the reporter only writes
the "why" of a material change caused by research.

**Material change** (:func:`material_change`), comparing a target's previous forecast version
with the new one:

- the mean moved by more than ``material_mean_change`` times the **old** forecast's sd, the sd
  recovered from its interval: ``sd = (ci_high - ci_low) / (2 z)``, ``z`` from ``ci_level``
  (with a zero-width old interval, any move counts);
- the status changed (estimated / no detectable effect / pending);
- both estimated, and the interval started or stopped containing zero.

The first version of a target is ``initial``, not material.
See docs/decisions.md "Forecast versioning and changelog".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Literal

from harness.core.models import Forecast

_EPS = 1e-12


@dataclass(frozen=True)
class Materiality:
    kind: Literal["initial", "material", "minor"]
    reasons: list[str] = field(default_factory=list)

    @property
    def material(self) -> bool:
        return self.kind == "material"


def forecast_sd(f: Forecast) -> float | None:
    """The sd implied by an estimated forecast's normal interval, or None."""
    if f.status != "estimated" or f.ci_low is None or f.ci_high is None or f.ci_level is None:
        return None
    z = NormalDist().inv_cdf(0.5 + f.ci_level / 2)
    return (f.ci_high - f.ci_low) / (2 * z)


def _contains_zero(f: Forecast) -> bool:
    assert f.ci_low is not None and f.ci_high is not None
    return f.ci_low <= 0.0 <= f.ci_high


def material_change(old: Forecast | None, new: Forecast, threshold: float) -> Materiality:
    if old is None:
        return Materiality("initial", ["first forecast version"])
    reasons: list[str] = []
    if old.status != new.status:
        reasons.append(f"status {old.status} -> {new.status}")
    elif new.status == "estimated":
        assert old.mean is not None and new.mean is not None
        sd = forecast_sd(old)
        delta = new.mean - old.mean
        if sd is not None and sd > _EPS:
            moved = delta / sd
            if abs(moved) > threshold:
                reasons.append(f"mean moved {moved:.2f} sd (threshold {threshold:g})")
        elif abs(delta) > _EPS:
            reasons.append("mean moved with a zero-width interval before")
        was, now = _contains_zero(old), _contains_zero(new)
        if was and not now:
            reasons.append("interval now excludes zero")
        elif now and not was:
            reasons.append("interval now contains zero")
    return Materiality("material" if reasons else "minor", reasons)
