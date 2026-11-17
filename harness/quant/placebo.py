"""Placebo-timestamp test (phase-4.md §4a; design §9 step 2, §10).

The real statistic is ``estimator(event_windows)``. Each of ``n`` placebo draws places windows of
the same lengths at random rows (seeded), never overlapping an event window, an excluded row
(e.g. a confounded bar) or each other, and evaluates the same estimator. Two-sided empirical
p-value (approved): ``p = (1 + #{|placebo| >= |real|}) / (n + 1)``. Windows are half-open row
ranges ``[start, end)``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from harness.quant.regression import InsufficientData

Window = tuple[int, int]
MAX_TRIES = 200  # placements tried per window before giving up


@dataclass(frozen=True)
class PlaceboResult:
    real: float
    placebo: list[float] = field(repr=False)
    p_value: float
    n: int
    seed: int

    def summary(self) -> dict[str, Any]:
        arr = np.asarray(self.placebo)
        return {
            "real": self.real,
            "p_value": self.p_value,
            "n": self.n,
            "seed": self.seed,
            "placebo_mean": float(arr.mean()),
            "placebo_sd": float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
            "placebo_q05": float(np.quantile(arr, 0.05)),
            "placebo_q95": float(np.quantile(arr, 0.95)),
        }


def placebo_test(
    n_rows: int,
    estimator: Callable[[list[Window]], float],
    event_windows: Sequence[Window],
    *,
    n: int,
    seed: int,
    exclude: Iterable[int] = (),
) -> PlaceboResult:
    if n < 1 or not event_windows:
        raise ValueError("placebo_test needs n >= 1 and at least one event window")
    blocked = np.zeros(n_rows, dtype=bool)
    for s, e in event_windows:
        blocked[s:e] = True
    for i in exclude:
        if 0 <= i < n_rows:
            blocked[i] = True
    real = float(estimator(list(event_windows)))
    rng = np.random.default_rng(seed)
    lengths = [e - s for s, e in event_windows]
    values: list[float] = []
    for _ in range(n):
        taken = blocked.copy()
        windows: list[Window] = []
        for length in lengths:
            for _try in range(MAX_TRIES):
                start = int(rng.integers(0, n_rows - length + 1))
                if not taken[start : start + length].any():
                    taken[start : start + length] = True
                    windows.append((start, start + length))
                    break
            else:
                raise InsufficientData(
                    f"no room for placebo windows of length {length} in {n_rows} rows"
                )
        values.append(float(estimator(windows)))
    extreme = sum(abs(v) >= abs(real) for v in values)
    return PlaceboResult(real=real, placebo=values, p_value=(1 + extreme) / (n + 1), n=n, seed=seed)
