"""Monte Carlo forecast intervals (phase-4.md §4c; design §9 step 1). Math only.

For one target, each draw (all from one seeded ``numpy`` generator, in this order):

1. every driver's probability from its band (:func:`harness.quant.band.sample_band`);
2. the drivers' outcomes from the joint model, given those probabilities;
3. every driver's cells ``(mu_yes, mu_no)`` jointly from their posterior ``N(mean, cov)``;
4. the target's effect ``y = sum_d mu_{d, outcome_d}`` (ASSUMPTION, kept from phase 2: driver
   effects add up).

The result is the predictive distribution of the target's return over the horizon (units of the
cells, :data:`harness.quant.combine.CELL_UNITS`). Reported: the mean, the sd and the central
50 / 80 / 95% intervals (empirical quantiles). With a bimodal mixture the mean can lie outside a
central interval; that is reported as it is. A null cell enters the math as mean 0, variance 0;
it is never stored or shown as 0.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256

import numpy as np
import numpy.typing as npt

from harness.quant.band import ProbabilityBand, sample_band
from harness.quant.joint import JointOutcomeModel

LEVELS = (0.5, 0.8, 0.95)


@dataclass(frozen=True)
class DriverDraw:
    band: ProbabilityBand
    mean: npt.NDArray[np.float64]  # (mu_yes, mu_no)
    cov: npt.NDArray[np.float64]  # 2 x 2


@dataclass(frozen=True)
class Interval:
    level: float
    low: float
    high: float


@dataclass(frozen=True)
class MCResult:
    mean: float
    sd: float
    intervals: tuple[Interval, ...]
    n: int
    seed: int

    def interval(self, level: float) -> Interval:
        for i in self.intervals:
            if abs(i.level - level) < 1e-12:
                return i
        raise KeyError(level)


def mc_seed(*parts: str) -> int:
    """A repeatable seed from strings (scenario id, as_of, target id)."""
    return int.from_bytes(sha256("|".join(parts).encode()).digest()[:4], "big")


def _cell_draws(d: DriverDraw, n: int, rng: np.random.Generator) -> npt.NDArray[np.float64]:
    cov = np.asarray(d.cov, dtype=float)
    if not np.any(cov):
        return np.tile(d.mean, (n, 1)).astype(float)
    # eigen square root: works for the singular covariances a precise gap gives
    w, v = np.linalg.eigh((cov + cov.T) / 2)
    root = v * np.sqrt(np.maximum(w, 0.0))
    out: npt.NDArray[np.float64] = d.mean + rng.standard_normal((n, 2)) @ root.T
    return out


def simulate(
    drivers: Sequence[DriverDraw],
    joint: JointOutcomeModel,
    *,
    n: int,
    seed: int,
    levels: Sequence[float] = LEVELS,
) -> MCResult:
    if not drivers:
        raise ValueError("no drivers")
    rng = np.random.default_rng(seed)
    p = np.column_stack([sample_band(d.band, n, rng) for d in drivers])
    outcomes = joint.sample(p, rng)
    y = np.zeros(n)
    for k, d in enumerate(drivers):
        cells = _cell_draws(d, n, rng)
        y += np.where(outcomes[:, k], cells[:, 0], cells[:, 1])
    intervals = tuple(
        Interval(
            float(lv),
            float(np.quantile(y, 0.5 - lv / 2)),
            float(np.quantile(y, 0.5 + lv / 2)),
        )
        for lv in levels
    )
    return MCResult(float(y.mean()), float(y.std()), intervals, n, seed)
