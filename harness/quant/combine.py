"""Precision-weighted combination of research and market evidence (phase-4.md §4c; design §9
step 3). Math only; see docs/decisions.md "Bayesian combine".

**Units.** A cell (one outcome x one target) is a simple return over the estimate horizon,
measured from just before the outcome is known (:data:`CELL_UNITS`, the impact analyst's
definition). The market attributor's ``beta`` is a return per 1.00 change in the driver's
probability (= 100 points). The two outcomes of a binary driver differ by exactly 1.00 in
probability, so

    beta = mu_yes - mu_no            (the gap, :data:`GAP_UNITS`)

ASSUMPTION: beta is measured on bar returns; reading it as the gap of a ``horizon_days`` return
assumes the price reaction is immediate and lasts the whole horizon (no drift, no reversal).

**Prior.** The research cells of one driver, ``x = (mu_yes, mu_no) ~ N(m, S)`` with
``S = diag(sd_yes^2, sd_no^2)`` (ASSUMPTION: the analysts' errors on the two outcomes are
independent). A cell without a number (an analyst null, or no estimate yet) gets the wide,
neutral prior ``N(0, neutral_sd^2)`` **only when market evidence passed**: a null means
"research found nothing", not "the effect is exactly 0". The result is then ``market_led``.
``min_prior_sd`` (when set) floors the sd of research cells before they are combined.

**Likelihood.** Passed market evidence observes ``a'x`` with ``a = (1, -1)`` and noise ``se``.
The Gaussian update (a Kalman step) is

    k      = S a / (a'S a + se^2)
    m_post = m + k (beta - a'm)
    S_post = S - k a'S

so the gap's posterior is exactly design §9's formula,
``(g/v + beta/se^2) / (1/v + 1/se^2)`` with ``g = a'm``, ``v = a'S a``, and a large se gets a small
weight automatically. The less certain cell takes more of the update, and the posterior cells are
correlated, so the Monte Carlo must draw them jointly (``cov``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
import numpy.typing as npt

from harness.core.models import EFFECT_UNITS, MARKET_BETA_UNITS

FloatArray = npt.NDArray[np.float64]

CELL_UNITS = EFFECT_UNITS
GAP_UNITS = "return difference yes minus no over the estimate horizon (= " + MARKET_BETA_UNITS + ")"
_A = np.array([1.0, -1.0])

CombineMethod = Literal["research", "research_and_market", "market_led"]


@dataclass(frozen=True)
class CellPrior:
    mean: float
    sd: float
    origin: Literal["research", "neutral"]

    @classmethod
    def neutral(cls, sd: float) -> CellPrior:
        """The wide prior centred at 0 for a cell research left without a number."""
        if not sd > 0:
            raise ValueError("neutral prior sd must be positive")
        return cls(mean=0.0, sd=sd, origin="neutral")


@dataclass(frozen=True)
class GapPosterior:
    mean: FloatArray  # (mu_yes, mu_no), CELL_UNITS
    cov: FloatArray  # 2 x 2
    gap_mean: float  # GAP_UNITS
    gap_sd: float


@dataclass(frozen=True)
class DriverPosterior:
    mean: FloatArray  # (mu_yes, mu_no), CELL_UNITS
    cov: FloatArray  # 2 x 2, CELL_UNITS squared
    prior_mean: FloatArray
    prior_sd: FloatArray  # after the min_prior_sd floor
    gap_mean: float  # GAP_UNITS
    gap_sd: float
    method: CombineMethod
    market_weight: float  # share of the gap's posterior precision that came from the market


def gap_update(mean: FloatArray, cov: FloatArray, *, beta: float, se: float) -> GapPosterior:
    """Condition ``N(mean, cov)`` of ``(mu_yes, mu_no)`` on ``beta = mu_yes - mu_no + e``."""
    if not se > 0:
        raise ValueError("se must be positive")
    sa = cov @ _A
    k = sa / (float(_A @ sa) + se**2)
    m = mean + k * (beta - float(_A @ mean))
    s = cov - np.outer(k, sa)
    s = (s + s.T) / 2
    return GapPosterior(m, s, float(_A @ m), math.sqrt(max(float(_A @ s @ _A), 0.0)))


def combine_driver(
    yes: CellPrior,
    no: CellPrior,
    *,
    beta: float | None,
    se: float | None,
    min_prior_sd: float | None = None,
) -> DriverPosterior:
    """Posterior of one driver's two cells; ``beta``/``se`` only from evidence that passed."""
    has_market = beta is not None and se is not None
    if not has_market and "neutral" in (yes.origin, no.origin):
        raise ValueError("a neutral prior is only used with market evidence that passed")
    floor = min_prior_sd if (has_market and min_prior_sd is not None) else 0.0
    sds = np.array(
        [c.sd if c.origin == "neutral" else max(c.sd, floor) for c in (yes, no)], dtype=float
    )
    m0 = np.array([yes.mean, no.mean], dtype=float)
    s0 = np.diag(sds**2)
    prior_var = float(sds @ sds)
    if not has_market:
        return DriverPosterior(
            m0, s0, m0, sds, float(m0[0] - m0[1]), math.sqrt(prior_var), "research", 0.0
        )
    assert beta is not None and se is not None
    post = gap_update(m0, s0, beta=beta, se=se)
    # a zero-variance prior cannot move, so the market gets no weight
    weight = (1 / se**2) / (1 / prior_var + 1 / se**2) if prior_var > 0 else 0.0
    method: CombineMethod = (
        "market_led" if "neutral" in (yes.origin, no.origin) else "research_and_market"
    )
    return DriverPosterior(post.mean, post.cov, m0, sds, post.gap_mean, post.gap_sd, method, weight)
