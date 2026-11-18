"""Holm-Bonferroni step-down multiple testing (session 4g; docs/decisions.md "Session 4g methods").

Sort the family's p-values ascending; the adjusted value of the i-th is
``max_{j <= i} min(1, (m - j + 1) p_(j))``, and a member is rejected when its adjusted value is at
most ``alpha``. This equals the step-down rule "reject ``p_(i) <= alpha / (m - i + 1)`` until the
first failure" and controls the family-wise error rate at ``alpha`` under any dependence.
Ties keep the input order.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class HolmResult:
    p: float
    adjusted: float
    rank: int  # 1 = smallest p
    family_size: int
    rejected: bool


def holm(p_values: Mapping[str, float], *, alpha: float) -> dict[str, HolmResult]:
    m = len(p_values)
    order = sorted(p_values, key=lambda k: p_values[k])  # stable: ties keep input order
    out: dict[str, HolmResult] = {}
    running = 0.0
    for i, key in enumerate(order, start=1):
        running = max(running, min(1.0, (m - i + 1) * p_values[key]))
        out[key] = HolmResult(p_values[key], running, i, m, running <= alpha + 1e-15)
    return out


def benjamini_hochberg(p_values: Mapping[str, float], *, alpha: float) -> dict[str, HolmResult]:
    """Benjamini-Hochberg step-up adjusted p-values (false-discovery rate at ``alpha``).

    Added in session 4g **for a post-hoc sensitivity analysis only**; the attributor's rule is
    Holm (``analysis.multiple_testing: holm``). Adjusted value of the i-th smallest:
    ``min_{j >= i} min(1, m p_(j) / j)``.
    """
    m = len(p_values)
    order = sorted(p_values, key=lambda k: p_values[k])
    adjusted = [0.0] * m
    running = 1.0
    for i in range(m, 0, -1):
        key = order[i - 1]
        running = min(running, min(1.0, m * p_values[key] / i))
        adjusted[i - 1] = running
    return {
        key: HolmResult(p_values[key], adjusted[i], i + 1, m, adjusted[i] <= alpha + 1e-15)
        for i, key in enumerate(order)
    }
