"""Forecast aggregator, v1 simple weighting (phase-2.md §2d; design §9 step 1). Math only.

**Evidence score** of one estimate (docs/decisions.md "Aggregator: v1 rules")::

    score = n_sources * mean_confidence

``n_sources`` counts the distinct ``source_id``s of the cited claims plus the distinct price
windows. ``mean_confidence`` averages the confidence of each cited claim and of each distinct
price window, which counts as ``PRICE_REF_CONFIDENCE`` (ASSUMPTION). Claims that are not in the
store add nothing. A score of 0 gets weight 0.

**Cell** (one outcome x one target): the ``estimated`` estimates are combined with weights
``w_i = score_i / sum(score)``; ``mean = sum w_i mu_i`` and ``var = sum w_i (sd_i^2 + mu_i^2) -
mean^2``. Nulls in a numeric cell are listed but do not move it. Otherwise the cell is
``no_detectable_effect`` if any estimate says so, else ``pending`` (also when no estimate exists,
or the estimated ones carry no evidence weight).

**Driver** (binary contract, probability ``p`` of yes)::

    E   = p * mu_yes + (1 - p) * mu_no
    Var = p * (sd_yes^2 + mu_yes^2) + (1 - p) * (sd_no^2 + mu_no^2) - E^2

A null cell enters this math as mu = 0, sd = 0; it is never stored or shown as 0. A pending
cell gives no mixture.

**Target:** means and variances of the drivers are added. ASSUMPTION (open question §16.5):
driver effects are additive and independent; correlated drivers make the interval too narrow
until phase 4 models joint outcomes. The interval is normal-approximate at ``ci_level``
(default 0.8). Any pending cell or missing probability -> ``pending``; every cell null ->
``no_detectable_effect`` with no number; otherwise ``estimated``.

Phase 4c adds ``aggregation="bayesian"`` (:mod:`harness.quant.bayesian`) behind the scenario's
``analysis.aggregation`` flag; this simple method stays the default.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from statistics import NormalDist
from typing import TYPE_CHECKING, Literal

from harness.core.models import Claim, Forecast, ImpactEstimate, ImpactTarget

if TYPE_CHECKING:
    from harness.quant.bayesian import BayesInputs

PRICE_REF_CONFIDENCE = 0.5  # ASSUMPTION: a price window is one source of middling confidence
DEFAULT_CI_LEVEL = 0.8  # ASSUMPTION: matches the 80% coverage check of design §15

CellStatus = Literal["estimated", "no_detectable_effect", "pending"]


@dataclass(frozen=True)
class Driver:
    contract_id: str
    yes_outcome_id: str
    no_outcome_id: str
    # 7c v3: the target ids it applies to (None: every target); a scoped driver is independent
    target_scope: frozenset[str] | None = None

    def applies_to(self, target_id: str) -> bool:
        return self.target_scope is None or target_id in self.target_scope


def target_drivers(drivers: Sequence[Driver], target_id: str) -> list[Driver]:
    """The drivers that apply to ``target_id``: unscoped first (in order), then scoped (7c v3).

    A target outside a driver's scope has no term for it: no cells and nothing in the forecast.
    With no scoped driver this is ``drivers`` unchanged.
    """
    mine = [d for d in drivers if d.applies_to(target_id)]
    return [d for d in mine if d.target_scope is None] + [
        d for d in mine if d.target_scope is not None
    ]


@dataclass(frozen=True)
class Cell:
    outcome_id: str
    target_id: str
    status: CellStatus
    mean: float | None = None
    sd: float | None = None
    estimate_ids: tuple[str, ...] = ()  # every estimate in the cell
    weights: dict[str, float] = field(default_factory=dict)  # estimated ones that set the number
    null_ids: tuple[str, ...] = ()
    pending_ids: tuple[str, ...] = ()
    note: str | None = None
    # aggregation: bayesian (phase 4c) only; see harness/quant/bayesian.py
    method: Literal["research", "research_and_market", "market_led"] | None = None
    prior_mean: float | None = None  # the research (or neutral) prior before market evidence
    prior_sd: float | None = None
    market_evidence_ref: str | None = None  # "mev_<...>@v<n>"
    gap_mean: float | None = None  # posterior yes - no of the driver (beta units)
    gap_sd: float | None = None
    market_weight: float | None = None  # share of the gap's precision from the market
    # 7c v2.1: the market evidence combined here did not pass (market_prior_from_unpassed)
    market_prior: bool = False
    # phase 4d: estimates of this cell the verifier panel holds back, id -> state
    held: dict[str, str] = field(default_factory=dict)


HeldState = Literal["awaiting_review", "escalated", "in_review", "rejected"]


@dataclass(frozen=True)
class Held:
    """An estimate the verifier panel holds back from the forecast (phase 4d)."""

    estimate_id: str
    outcome_id: str
    target_id: str
    state: HeldState


@dataclass(frozen=True)
class AggregateResult:
    forecasts: list[Forecast]
    cells: dict[tuple[str, str], Cell]  # (outcome_id, target_id) -> cell


def evidence_score(estimate: ImpactEstimate, claims: Mapping[str, Claim]) -> float:
    sources: set[tuple[str, ...]] = set()
    confidences: list[float] = []
    for cid in dict.fromkeys(estimate.claim_ids):
        c = claims.get(cid)
        if c is None:
            continue
        sources.add(("claim", c.source_id))
        confidences.append(c.confidence)
    for r in dict.fromkeys(
        (r.ticker, r.start.isoformat(), r.end.isoformat()) for r in estimate.price_refs
    ):
        sources.add(("price", *r))
        confidences.append(PRICE_REF_CONFIDENCE)
    if not confidences:
        return 0.0
    return len(sources) * (sum(confidences) / len(confidences))


def combine_cell(
    outcome_id: str,
    target_id: str,
    estimates: Sequence[ImpactEstimate],
    claims: Mapping[str, Claim],
) -> Cell:
    ids = tuple(e.id for e in estimates)
    nulls = tuple(e.id for e in estimates if e.status == "no_detectable_effect")
    pend = tuple(e.id for e in estimates if e.status == "pending")
    numeric = [e for e in estimates if e.status == "estimated"]
    common = dict(
        outcome_id=outcome_id,
        target_id=target_id,
        estimate_ids=ids,
        null_ids=nulls,
        pending_ids=pend,
    )
    if numeric:
        scores = {e.id: evidence_score(e, claims) for e in numeric}
        total = sum(scores.values())
        if total > 0:
            w = {eid: s / total for eid, s in scores.items()}
            mean = sum(w[e.id] * e.mean for e in numeric if e.mean is not None)
            second = sum(
                w[e.id] * (e.sd**2 + e.mean**2)
                for e in numeric
                if e.mean is not None and e.sd is not None
            )
            sd = math.sqrt(max(second - mean**2, 0.0))
            return Cell(status="estimated", mean=mean, sd=sd, weights=w, **common)  # type: ignore[arg-type]
        if not nulls:
            return Cell(status="pending", note="no evidence weight", **common)  # type: ignore[arg-type]
    if nulls:
        return Cell(status="no_detectable_effect", **common)  # type: ignore[arg-type]
    return Cell(status="pending", note=None if estimates else "no estimate", **common)  # type: ignore[arg-type]


def _moments(cell: Cell) -> tuple[float, float] | None:
    if cell.status == "estimated" and cell.mean is not None and cell.sd is not None:
        return cell.mean, cell.sd
    if cell.status == "no_detectable_effect":
        return 0.0, 0.0  # math only: a null is never stored or shown as 0
    return None


def driver_mixture(p: float, yes: Cell, no: Cell) -> tuple[float, float] | None:
    """(mean, variance) of the binary mixture, or None if a cell is pending."""
    my, mn = _moments(yes), _moments(no)
    if my is None or mn is None:
        return None
    (mu_y, sd_y), (mu_n, sd_n) = my, mn
    mean = p * mu_y + (1 - p) * mu_n
    var = p * (sd_y**2 + mu_y**2) + (1 - p) * (sd_n**2 + mu_n**2) - mean**2
    return mean, max(var, 0.0)


def aggregate(
    *,
    scenario_id: str,
    as_of: datetime,
    targets: Sequence[ImpactTarget],
    drivers: Sequence[Driver],
    probabilities: Mapping[str, float | None],
    estimates: Sequence[ImpactEstimate],
    claims: Mapping[str, Claim],
    ci_level: float = DEFAULT_CI_LEVEL,
    aggregation: Literal["simple", "bayesian"] = "simple",
    bayes: BayesInputs | None = None,
    held: Sequence[Held] = (),
) -> AggregateResult:
    """One Forecast per target (id ``fct_<target id>``, created at ``as_of``) and every cell.

    ``aggregation="bayesian"`` (phase 4c) needs ``bayes`` and is computed by
    :func:`harness.quant.bayesian.aggregate_bayesian`; ``simple`` is the phase 2 method below.
    ``held`` (phase 4d) lists estimates the verifier panel holds back; they are not in
    ``estimates`` and are only recorded on their cells and forecasts.
    """
    return attach_held(
        _aggregate(
            scenario_id=scenario_id,
            as_of=as_of,
            targets=targets,
            drivers=drivers,
            probabilities=probabilities,
            estimates=estimates,
            claims=claims,
            ci_level=ci_level,
            aggregation=aggregation,
            bayes=bayes,
        ),
        held,
    )


def attach_held(result: AggregateResult, held: Sequence[Held]) -> AggregateResult:
    if not held:
        return result
    cells = dict(result.cells)
    for h in held:
        key = (h.outcome_id, h.target_id)
        if key in cells:
            c = cells[key]
            note = c.note
            if c.status == "pending":
                note = (
                    "escalated for human review"
                    if h.state == "escalated"
                    else ("awaiting review" if h.state == "awaiting_review" else "in review")
                )
            cells[key] = replace(c, held={**c.held, h.estimate_id: h.state}, note=note)
    forecasts = []
    for f in result.forecasts:
        mine = {h.estimate_id: h.state for h in held if h.target_id == f.target_id}
        forecasts.append(f.model_copy(update={"held_estimates": mine}) if mine else f)
    return AggregateResult(forecasts=forecasts, cells=cells)


def _aggregate(
    *,
    scenario_id: str,
    as_of: datetime,
    targets: Sequence[ImpactTarget],
    drivers: Sequence[Driver],
    probabilities: Mapping[str, float | None],
    estimates: Sequence[ImpactEstimate],
    claims: Mapping[str, Claim],
    ci_level: float,
    aggregation: Literal["simple", "bayesian"],
    bayes: BayesInputs | None,
) -> AggregateResult:
    if aggregation == "bayesian":
        if bayes is None:
            raise ValueError("aggregation 'bayesian' needs bayes inputs")
        from harness.quant.bayesian import aggregate_bayesian

        return aggregate_bayesian(
            scenario_id=scenario_id,
            as_of=as_of,
            targets=targets,
            drivers=drivers,
            probabilities=probabilities,
            estimates=estimates,
            claims=claims,
            ci_level=ci_level,
            bayes=bayes,
        )
    if aggregation != "simple":
        raise ValueError(f"unknown aggregation {aggregation!r}")
    z = NormalDist().inv_cdf(0.5 + ci_level / 2)
    cells: dict[tuple[str, str], Cell] = {}
    forecasts: list[Forecast] = []
    for target in targets:
        mine = [e for e in estimates if e.target_id == target.id]
        mean_total = var_total = 0.0
        pending = False
        used: dict[str, float] = {}
        target_cells: list[Cell] = []
        for d in target_drivers(drivers, target.id):
            pair = []
            for oid in (d.yes_outcome_id, d.no_outcome_id):
                c = combine_cell(oid, target.id, [e for e in mine if e.outcome_id == oid], claims)
                cells[(oid, target.id)] = c
                pair.append(c)
            target_cells += pair
            p = probabilities.get(d.contract_id)
            if p is None:
                pending = True
                continue
            used[d.yes_outcome_id], used[d.no_outcome_id] = p, 1 - p
            mix = driver_mixture(p, pair[0], pair[1])
            if mix is None:
                pending = True
                continue
            mean_total += mix[0]
            var_total += mix[1]
        inputs = [eid for c in target_cells for eid in c.estimate_ids if eid not in c.pending_ids]
        base = dict(
            id=f"fct_{target.id}",
            created_at=as_of,
            scenario_id=scenario_id,
            as_of=as_of,
            target_id=target.id,
            input_estimate_ids=inputs,
            probabilities_used=used,
        )
        if pending or any(c.status == "pending" for c in target_cells):
            forecasts.append(Forecast(status="pending", **base))  # type: ignore[arg-type]
        elif all(c.status == "no_detectable_effect" for c in target_cells):
            forecasts.append(Forecast(status="no_detectable_effect", **base))  # type: ignore[arg-type]
        else:
            half = z * math.sqrt(var_total)
            forecasts.append(
                Forecast(
                    status="estimated",
                    mean=mean_total,
                    ci_low=mean_total - half,
                    ci_high=mean_total + half,
                    ci_level=ci_level,
                    **base,  # type: ignore[arg-type]
                )
            )
    return AggregateResult(forecasts=forecasts, cells=cells)
