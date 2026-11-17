"""Circular block bootstrap for a statistic over a time series (phase-4.md §4a).

Each draw concatenates blocks of ``block_len`` consecutive values starting at random positions,
wrapping around the end, cut to the series' length. Percentile interval at ``level``. The
default block length is ``ceil(n ** (1/3))`` (ASSUMPTION, a common rule of thumb). Seeded.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from harness.quant.regression import InsufficientData


def default_block_len(n: int) -> int:
    return max(1, int(math.ceil(float(n) ** (1.0 / 3.0))))


@dataclass(frozen=True)
class BootstrapResult:
    estimate: float
    low: float
    high: float
    level: float
    block_len: int
    n_boot: int
    seed: int

    def summary(self) -> dict[str, Any]:
        return dict(self.__dict__)


def bootstrap_ci(
    series: np.ndarray | pd.Series,
    statistic: Callable[[np.ndarray], Any],
    *,
    block_len: int | None = None,
    n_boot: int = 1000,
    level: float = 0.8,
    seed: int,
) -> BootstrapResult:
    if not 0.0 < level < 1.0:
        raise ValueError("level must be between 0 and 1")
    x = np.asarray(series, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n < 2:
        raise InsufficientData(f"{n} values; the bootstrap needs at least 2")
    b = block_len or default_block_len(n)
    if b < 1:
        raise ValueError("block_len must be positive")
    rng = np.random.default_rng(seed)
    n_blocks = math.ceil(n / b)
    offsets = np.arange(b)
    draws = np.empty(n_boot)
    for i in range(n_boot):
        starts = rng.integers(0, n, n_blocks)
        idx = ((starts[:, None] + offsets[None, :]) % n).ravel()[:n]
        draws[i] = float(statistic(x[idx]))
    alpha = (1.0 - level) / 2.0
    return BootstrapResult(
        estimate=float(statistic(x)),
        low=float(np.quantile(draws, alpha)),
        high=float(np.quantile(draws, 1.0 - alpha)),
        level=level,
        block_len=b,
        n_boot=n_boot,
        seed=seed,
    )
