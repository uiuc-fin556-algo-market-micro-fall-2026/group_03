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

**Shape** (phase-5.md §5a; docs/decisions.md "Forecast shape"). With ``shape=True`` the result also
carries a binned density of the same draws (no extra randomness), so a frontend can draw the
belief curve, bimodal or not, without computing anything; and the **band-widening factor**: the
``widening_level`` interval width with the probability bands divided by the width with every band
switched off. The band-off draws come from a **separate generator** (same seed, own stream) that
consumes the band's normals and discards them, so both runs share every other random number and
the factor isolates the band (common random numbers). The main stream is never touched: mean, sd
and intervals are identical with ``shape`` on or off.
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
SHAPE_BINS = 40
# ASSUMPTION: the bins span the central 99.8% of the draws; the rest is reported as tail mass.
SHAPE_RANGE = (0.001, 0.999)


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
class Shape:
    """A binned density of the draws: ``density[i]`` over ``[edges[i], edges[i+1])``."""

    edges: tuple[float, ...]
    density: tuple[float, ...]  # per unit of the effect; integrates to ``mass_in_range``
    mass_in_range: float  # share of the draws inside the bins
    band_widening: float | None  # None when the band-off interval has zero width
    widening_level: float


@dataclass(frozen=True)
class MCResult:
    mean: float
    sd: float
    intervals: tuple[Interval, ...]
    n: int
    seed: int
    shape: Shape | None = None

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


def _draws(
    drivers: Sequence[DriverDraw],
    joint: JointOutcomeModel,
    n: int,
    rng: np.random.Generator,
    *,
    band_off: bool = False,
) -> npt.NDArray[np.float64]:
    cols = []
    for d in drivers:
        drawn = sample_band(d.band, n, rng)  # drawn even when discarded: keeps streams aligned
        cols.append(np.full(n, d.band.p, dtype=float) if band_off else drawn)
    outcomes = joint.sample(np.column_stack(cols), rng)
    y = np.zeros(n)
    for k, d in enumerate(drivers):
        cells = _cell_draws(d, n, rng)
        y += np.where(outcomes[:, k], cells[:, 0], cells[:, 1])
    return y


def _width(y: npt.NDArray[np.float64], level: float) -> float:
    return float(np.quantile(y, 0.5 + level / 2) - np.quantile(y, 0.5 - level / 2))


def _shape(
    y: npt.NDArray[np.float64],
    drivers: Sequence[DriverDraw],
    joint: JointOutcomeModel,
    seed: int,
    widening_level: float,
) -> Shape:
    lo, hi = (float(np.quantile(y, q)) for q in SHAPE_RANGE)
    if hi <= lo:  # (near) point mass: one narrow range around it
        lo, hi = lo - 1e-9, hi + 1e-9
    counts, edges = np.histogram(y, bins=SHAPE_BINS, range=(lo, hi))
    density = counts / (len(y) * np.diff(edges))
    off = _draws(drivers, joint, len(y), np.random.default_rng(seed), band_off=True)
    off_width = _width(off, widening_level)
    return Shape(
        edges=tuple(float(e) for e in edges),
        density=tuple(float(v) for v in density),
        mass_in_range=float(counts.sum() / len(y)),
        band_widening=_width(y, widening_level) / off_width if off_width > 0 else None,
        widening_level=widening_level,
    )


def simulate(
    drivers: Sequence[DriverDraw],
    joint: JointOutcomeModel,
    *,
    n: int,
    seed: int,
    levels: Sequence[float] = LEVELS,
    shape: bool = False,
    widening_level: float = 0.8,
) -> MCResult:
    if not drivers:
        raise ValueError("no drivers")
    y = _draws(drivers, joint, n, np.random.default_rng(seed))
    intervals = tuple(
        Interval(
            float(lv),
            float(np.quantile(y, 0.5 - lv / 2)),
            float(np.quantile(y, 0.5 + lv / 2)),
        )
        for lv in levels
    )
    return MCResult(
        float(y.mean()),
        float(y.std()),
        intervals,
        n,
        seed,
        _shape(y, drivers, joint, seed, widening_level) if shape else None,
    )
