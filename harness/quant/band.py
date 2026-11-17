"""The probability band of a driver (phase-4.md §4c; design §9 step 1). Math only.

The outcome probability is not known exactly: the venue of record quotes a spread, and other
venues quote a different price. Both widen the band (docs/decisions.md "Probability band"):

    sd = sqrt((spread / 2)^2 + gap^2)

``spread = ask - bid`` on the venue of record; ``fallback_spread`` when its book is empty
(ASSUMPTION: 0.10 by default, ``analysis.band_fallback_spread``). ``gap`` is the largest
``|p_record - p_other|`` over the other venues' quotes (mid, else ``last``), 0 with no other venue.
All in probability units (0-1).

**Draws** (ASSUMPTION): normal on the logit scale, centred at ``logit(p)``, with the logit sd set
from ``sd`` by the delta method, ``sd / (p (1 - p))``, so draws stay inside (0, 1) and a narrow
band has about the stated sd. A probability of exactly 0 or 1 (a resolved driver) or ``sd = 0``
gives no band.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

PROBABILITY_UNITS = "probability (0-1)"
_EDGE = 1e-4


@dataclass(frozen=True)
class ProbabilityBand:
    contract_id: str
    p: float  # centre: the venue of record's probability
    sd: float  # PROBABILITY_UNITS
    spread: float | None = None  # None: empty book (fallback used) or resolved
    cross_venue_gap: float = 0.0
    note: str | None = None


def band_sd(
    p: float, spread: float | None, other_venue_ps: Sequence[float], fallback_spread: float
) -> float:
    half = (spread if spread is not None else fallback_spread) / 2
    gap = max((abs(p - q) for q in other_venue_ps), default=0.0)
    return math.sqrt(half**2 + gap**2)


def sample_band(band: ProbabilityBand, n: int, rng: np.random.Generator) -> npt.NDArray[np.float64]:
    p = band.p
    if band.sd <= 0 or p <= 0.0 or p >= 1.0:
        return np.full(n, p, dtype=float)
    pc = min(max(p, _EDGE), 1 - _EDGE)
    s = band.sd / (pc * (1 - pc))
    z = math.log(pc / (1 - pc)) + s * rng.standard_normal(n)
    out: npt.NDArray[np.float64] = 1.0 / (1.0 + np.exp(-z))
    return np.clip(out, _EDGE / 10, 1 - _EDGE / 10)
