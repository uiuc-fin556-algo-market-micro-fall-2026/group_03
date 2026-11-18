"""Why is the combined forecast interval wide? Session 4f, item 3 (diagnostics, not a check).

The protocol (docs/decisions.md "Session 4f methods", written before it ran), for the honest
simulated analyst (arm B) at the scenario's ``min_prior_sd``:

- **(a) sampling noise:** a seed-cluster bootstrap CI of the coverage (the targets of a seed share
  its outcomes and probabilities, so they are not independent);
- **(b) simulation-based calibration (SBC):** synthetic truths drawn from the system's own inputs
  (the forecast's cells, probabilities, bands and joint model), no truth needed. ``sbc_band``
  draws the probability from the band as the forecast does (a check of the machinery: ~80% by
  construction); ``sbc_face_value`` takes the market probability at face value (the generator's
  world: outcomes drawn at ``p``). If the second is well above 80%, the band widens the interval
  beyond what the outcomes support;
- **(c) ablations against the real truth:** the same forecast with the band off, and with
  independent outcomes instead of the copula.

The Monte Carlo inputs are rebuilt from the forecast's cells exactly as the aggregator builds
them (a test checks that the rebuilt draws reproduce the forecast's interval).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np
import numpy.typing as npt

from harness.quant.aggregate import Cell, Driver
from harness.quant.band import ProbabilityBand, sample_band
from harness.quant.joint import JointOutcomeModel
from harness.quant.montecarlo import DriverDraw, _cell_draws

SBC_DRAWS = 400


def draws_from_cells(
    target_id: str,
    drivers: Sequence[Driver],
    cells: Mapping[tuple[str, str], Cell],
    probabilities: Mapping[str, float | None],
    bands: Mapping[str, ProbabilityBand],
) -> list[DriverDraw] | None:
    """The aggregator's Monte Carlo inputs for one target, from its cells (None if pending)."""
    out = []
    for d in drivers:
        yes, no = cells[(d.yes_outcome_id, target_id)], cells[(d.no_outcome_id, target_id)]
        p = probabilities.get(d.contract_id)
        if p is None:
            return None
        band = bands.get(d.contract_id)
        sd = band.sd if band is not None and 0.0 < p < 1.0 else 0.0

        def moments(c: Cell) -> tuple[float, float] | None:
            if c.status == "estimated" and c.mean is not None and c.sd is not None:
                return c.mean, c.sd
            if c.status == "no_detectable_effect":
                return 0.0, 0.0
            return None

        my, mn = moments(yes), moments(no)
        if my is None or mn is None:
            return None
        cov_yn = 0.0
        if yes.gap_sd is not None and yes.market_evidence_ref is not None:
            # posterior cells are correlated: var(gap) = var_y + var_n - 2 cov
            cov_yn = (my[1] ** 2 + mn[1] ** 2 - yes.gap_sd**2) / 2
        cov = np.array([[my[1] ** 2, cov_yn], [cov_yn, mn[1] ** 2]])
        out.append(DriverDraw(ProbabilityBand(d.contract_id, p, sd), np.array([my[0], mn[0]]), cov))
    return out


def predictive_draws(
    draws: Sequence[DriverDraw], joint: JointOutcomeModel, n: int, rng: np.random.Generator
) -> npt.NDArray[np.float64]:
    """Draws of the target's effect, in the order :func:`harness.quant.montecarlo.simulate` uses."""
    p = np.column_stack([sample_band(d.band, n, rng) for d in draws])
    outcomes = joint.sample(p, rng)
    y = np.zeros(n)
    for k, d in enumerate(draws):
        cells = _cell_draws(d, n, rng)
        y += np.where(outcomes[:, k], cells[:, 0], cells[:, 1])
    return y


def face_value(draws: Sequence[DriverDraw]) -> list[DriverDraw]:
    """The same inputs with the probability band switched off."""
    return [replace(d, band=replace(d.band, sd=0.0)) for d in draws]


def sbc_coverage(
    draws: Sequence[DriverDraw],
    joint: JointOutcomeModel,
    low: float,
    high: float,
    *,
    seed: int,
    n: int = SBC_DRAWS,
) -> dict[str, float]:
    rng = np.random.default_rng(seed)
    with_band = predictive_draws(draws, joint, n, rng)
    at_face = predictive_draws(face_value(draws), joint, n, rng)
    return {
        "sbc_band": float(np.mean((with_band >= low) & (with_band <= high))),
        "sbc_face_value": float(np.mean((at_face >= low) & (at_face <= high))),
    }


def cluster_bootstrap(
    hits_by_seed: Mapping[int, Sequence[bool]], *, draws: int = 4000, seed: int = 0
) -> dict[str, Any]:
    """Coverage and its 90% CI, resampling whole seeds with replacement."""
    seeds = sorted(hits_by_seed)
    if not seeds:
        return {"coverage": None, "ci90": None, "seeds": 0}
    hits = np.array([sum(hits_by_seed[s]) for s in seeds], dtype=float)
    ns = np.array([len(hits_by_seed[s]) for s in seeds], dtype=float)
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(seeds), size=(draws, len(seeds)))
    boot = hits[pick].sum(axis=1) / ns[pick].sum(axis=1)
    return {
        "coverage": float(hits.sum() / ns.sum()),
        "ci90": [float(np.quantile(boot, 0.05)), float(np.quantile(boot, 0.95))],
        "binomial_sd": float(np.sqrt(0.8 * 0.2 / ns.sum())),
        "seeds": len(seeds),
        "n": int(ns.sum()),
    }
