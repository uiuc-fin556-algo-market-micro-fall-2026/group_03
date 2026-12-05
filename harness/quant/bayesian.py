"""Aggregator, ``aggregation: bayesian`` (phase-4.md §4c; design §9 steps 1 and 3). Math only.

Per target and driver:

1. The research prior of each cell is phase 2's cell (:func:`harness.quant.aggregate.combine_cell`,
   evidence-score weighting of the analysts' estimates).
2. If the latest :class:`MarketEvidence` for (target, driver) **passed**, its beta is combined with
   the two cells (:func:`harness.quant.combine.combine_driver`). A cell research left without a
   number (null, pending or no estimate) then gets the wide neutral prior ``N(0,
   neutral_prior_sd^2)`` and the result is ``market_led``. Evidence that did not pass is ignored,
   so a null stays null, unless ``market_prior_from_unpassed`` (7c v2.1): then the latest
   evidence with a beta and se is combined the same way whether it passed or not (an
   ``insufficient_data`` latest version falls back to the newest earlier one with a beta), the
   forecast is ``bayesian_market_prior``, and one that rests on nothing else keeps the label
   ``no_detectable_label`` next to its number.
3. The drivers are drawn by Monte Carlo (:func:`harness.quant.montecarlo.simulate`) with each
   driver's probability band and the joint outcome model.

Status rules are phase 2's: a missing probability or a cell still pending gives ``pending``; every
cell null gives ``no_detectable_effect`` with no number; otherwise ``estimated``. The Monte Carlo
seed comes from the scenario id and the target id only (not ``as_of``), so the same inputs give
the same numbers at every event and a new forecast version means the inputs changed.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

import numpy as np

from harness.core.models import (
    Claim,
    Forecast,
    ForecastInterval,
    ForecastShape,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
)
from harness.quant.aggregate import AggregateResult, Cell, Driver, combine_cell, target_drivers
from harness.quant.band import ProbabilityBand
from harness.quant.combine import CellPrior, DriverPosterior, combine_driver
from harness.quant.joint import BlockJoint, JointOutcomeModel
from harness.quant.montecarlo import LEVELS, DriverDraw, Shape, mc_seed, simulate


@dataclass(frozen=True)
class BayesInputs:
    bands: Mapping[str, ProbabilityBand]  # contract id -> band (its sd is used; p comes separately)
    joint: JointOutcomeModel
    market_evidence: Sequence[MarketEvidence] = ()
    mc_draws: int = 20_000
    neutral_prior_sd: float = 0.10
    min_prior_sd: float | None = None
    shape: bool = True  # phase 5a: store the binned density; never changes the numbers
    # session 5d what-if: contract ids whose outcome the caller fixed (p = 1 or 0). Their band
    # keeps its market sd so its random numbers are still drawn (harness/quant/band.py).
    fixed: frozenset[str] = frozenset()
    # 7c v2.1: also combine market evidence that did not pass (see the module docstring)
    unpassed_prior: bool = False


def latest_passed(evidence: Sequence[MarketEvidence]) -> dict[tuple[str, str], MarketEvidence]:
    """(target id, contract id) -> the latest version, kept only if it passed."""
    latest: dict[str, MarketEvidence] = {}
    for e in evidence:
        if e.id not in latest or e.version > latest[e.id].version:
            latest[e.id] = e
    return {
        (e.target_id, e.contract_id): e
        for e in latest.values()
        if e.status == "passed" and e.beta is not None and e.se is not None
    }


def usable_evidence(
    evidence: Sequence[MarketEvidence], *, unpassed: bool
) -> dict[tuple[str, str], MarketEvidence]:
    """(target id, contract id) -> the evidence combined with research.

    ``unpassed`` False: :func:`latest_passed`. True (7c v2.1): the latest version with a beta and
    se that is not ``insufficient_data``, passed or not.
    """
    if not unpassed:
        return latest_passed(evidence)
    best: dict[str, MarketEvidence] = {}
    for e in evidence:
        if e.status == "insufficient_data" or e.beta is None or e.se is None:
            continue
        if e.id not in best or e.version > best[e.id].version:
            best[e.id] = e
    return {(e.target_id, e.contract_id): e for e in best.values()}


def _prior(cell: Cell, neutral_sd: float) -> CellPrior:
    if cell.status == "estimated" and cell.mean is not None and cell.sd is not None:
        return CellPrior(cell.mean, cell.sd, "research")
    return CellPrior.neutral(neutral_sd)


def _posterior_cell(
    cell: Cell, post: DriverPosterior, k: int, ref: str, *, passed: bool = True
) -> Cell:
    market_led = post.method == "market_led" and cell.status != "estimated"
    evidence = "market evidence" if passed else "market evidence that did not pass"
    return replace(
        cell,
        status="estimated",
        mean=float(post.mean[k]),
        sd=math.sqrt(max(float(post.cov[k, k]), 0.0)),
        method="market_led" if post.method == "market_led" else post.method,
        prior_mean=float(post.prior_mean[k]),
        prior_sd=float(post.prior_sd[k]),
        market_evidence_ref=ref,
        gap_mean=post.gap_mean,
        gap_sd=post.gap_sd,
        market_weight=post.market_weight,
        note=(
            f"research gave no number; wide neutral prior combined with {evidence}"
            if market_led
            else cell.note
        ),
        market_prior=not passed,
    )


def _research_cell(cell: Cell) -> Cell:
    if cell.status != "estimated":
        return cell
    return replace(cell, method="research", prior_mean=cell.mean, prior_sd=cell.sd)


def _moments(cell: Cell) -> tuple[float, float] | None:
    if cell.status == "estimated" and cell.mean is not None and cell.sd is not None:
        return cell.mean, cell.sd
    if cell.status == "no_detectable_effect":
        return 0.0, 0.0  # math only: a null is never stored or shown as 0
    return None


def _shape(s: Shape | None) -> ForecastShape | None:
    if s is None:
        return None
    return ForecastShape(
        bin_edges=list(s.edges),
        density=list(s.density),
        mass_in_range=min(max(s.mass_in_range, 0.0), 1.0),
        band_widening=s.band_widening,
        widening_level=s.widening_level,
    )


def aggregate_bayesian(
    *,
    scenario_id: str,
    as_of: datetime,
    targets: Sequence[ImpactTarget],
    drivers: Sequence[Driver],
    probabilities: Mapping[str, float | None],
    estimates: Sequence[ImpactEstimate],
    claims: Mapping[str, Claim],
    ci_level: float,
    bayes: BayesInputs,
) -> AggregateResult:
    levels = tuple(sorted({*LEVELS, ci_level}))
    evidence = usable_evidence(bayes.market_evidence, unpassed=bayes.unpassed_prior)
    cells: dict[tuple[str, str], Cell] = {}
    forecasts: list[Forecast] = []
    for target in targets:
        mine = [e for e in estimates if e.target_id == target.id]
        pending = False
        market_led = False
        market_prior = False  # 7c v2.1: some evidence combined here did not pass
        detected = False  # a research number or passed evidence
        used: dict[str, float] = {}
        band_sd: dict[str, float] = {}
        refs: list[str] = []
        draws: list[DriverDraw] = []
        target_cells: list[Cell] = []
        active = target_drivers(drivers, target.id)
        n_core = sum(1 for d in active if d.target_scope is None)
        # 7c v3: scoped drivers are drawn independently, after the unscoped drivers' joint model
        joint: JointOutcomeModel = (
            bayes.joint if n_core == len(active) else BlockJoint(bayes.joint, n_core)
        )
        for d in active:
            yes, no = (
                combine_cell(oid, target.id, [e for e in mine if e.outcome_id == oid], claims)
                for oid in (d.yes_outcome_id, d.no_outcome_id)
            )
            detected |= "estimated" in (yes.status, no.status)
            ev = evidence.get((target.id, d.contract_id))
            post: DriverPosterior | None = None
            if ev is not None:
                assert ev.beta is not None and ev.se is not None
                passed = ev.status == "passed"
                detected |= passed
                market_prior |= not passed
                ref = f"{ev.id}@v{ev.version}"
                post = combine_driver(
                    _prior(yes, bayes.neutral_prior_sd),
                    _prior(no, bayes.neutral_prior_sd),
                    beta=ev.beta,
                    se=ev.se,
                    min_prior_sd=bayes.min_prior_sd,
                )
                yes = _posterior_cell(yes, post, 0, ref, passed=passed)
                no = _posterior_cell(no, post, 1, ref, passed=passed)
                refs.append(ref)
                market_led |= post.method == "market_led"
            else:
                yes, no = _research_cell(yes), _research_cell(no)
            cells[(d.yes_outcome_id, target.id)] = yes
            cells[(d.no_outcome_id, target.id)] = no
            target_cells += [yes, no]
            p = probabilities.get(d.contract_id)
            if p is None:
                pending = True
                continue
            used[d.yes_outcome_id], used[d.no_outcome_id] = p, 1 - p
            band = bayes.bands.get(d.contract_id)
            open_ = 0.0 < p < 1.0
            keep = band is not None and (open_ or d.contract_id in bayes.fixed)
            sd = band.sd if band is not None and keep else 0.0
            band_sd[d.contract_id] = sd if open_ else 0.0
            if post is not None:
                mean, cov = post.mean, post.cov
            else:
                my, mn = _moments(yes), _moments(no)
                if my is None or mn is None:
                    pending = True
                    continue
                mean = np.array([my[0], mn[0]])
                cov = np.diag([my[1] ** 2, mn[1] ** 2])
            draws.append(DriverDraw(ProbabilityBand(d.contract_id, p, sd), mean, cov))
        inputs = [eid for c in target_cells for eid in c.estimate_ids if eid not in c.pending_ids]
        base = dict(
            id=f"fct_{target.id}",
            created_at=as_of,
            scenario_id=scenario_id,
            as_of=as_of,
            target_id=target.id,
            input_estimate_ids=inputs,
            probabilities_used=used,
            method=(
                "bayesian_market_prior"
                if market_prior
                else ("bayesian_market_led" if market_led else "bayesian")
            ),
            market_evidence_refs=refs,
            probability_band_sd=band_sd,
            joint_model=joint.name,
        )
        if pending or any(c.status == "pending" for c in target_cells):
            forecasts.append(Forecast(status="pending", **base))  # type: ignore[arg-type]
            continue
        if all(c.status == "no_detectable_effect" for c in target_cells):
            forecasts.append(Forecast(status="no_detectable_effect", **base))  # type: ignore[arg-type]
            continue
        seed = mc_seed(scenario_id, target.id)
        mc = simulate(
            draws,
            joint,
            n=bayes.mc_draws,
            seed=seed,
            levels=levels,
            shape=bayes.shape,
            widening_level=ci_level,
        )
        main = mc.interval(ci_level)
        forecasts.append(
            Forecast(
                status="estimated",
                mean=mc.mean,
                sd=mc.sd,
                ci_low=main.low,
                ci_high=main.high,
                ci_level=ci_level,
                intervals=[
                    ForecastInterval(level=i.level, low=i.low, high=i.high) for i in mc.intervals
                ],
                mc_draws=mc.n,
                mc_seed=seed,
                shape=_shape(mc.shape),
                no_detectable_label=market_prior and not detected,
                **base,  # type: ignore[arg-type]
            )
        )
    return AggregateResult(forecasts=forecasts, cells=cells)
