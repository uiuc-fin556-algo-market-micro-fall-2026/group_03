"""The API's reads, as plain functions over one run store at one ``as_of`` (phase-5.md §5a).

Every object read goes through ``store.objects.as_of(as_of)`` and every log read keeps rows with
``created_at <= as_of`` (log rows carry the replay clock's time), so nothing after ``as_of`` is
returned. Determinism to code: the matrix cells are the aggregator's own cells (no new math).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from statistics import NormalDist

from harness.api.models import (
    CellOut,
    DiscoveryCounts,
    ForecastList,
    ForecastOut,
    MatrixOut,
    Meta,
    RunSummary,
    ScenarioDetail,
    ScenarioSummary,
)
from harness.api.runs import ApiError, ReadAt, RunInfo, RunRegistry, old_run, scenario_config
from harness.core.models import (
    ActorProfile,
    Claim,
    DriverMarket,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    Scenario,
)
from harness.core.scenario_config import ScenarioConfig
from harness.quant.aggregate import DEFAULT_CI_LEVEL, Cell, Driver, Held, aggregate
from harness.quant.bayesian import BayesInputs
from harness.quant.joint import IndependentOutcomes
from harness.runtime.forecasting import _drivers  # the forecaster's own driver list
from harness.store import StoreView
from harness.verify.accepted import accepted_evidence, hold_flagged, verified_inputs


def meta(r: ReadAt) -> Meta:
    return Meta(**r.meta())


def scenario_at(r: ReadAt) -> Scenario:
    found = r.store.objects.as_of(r.as_of).get(r.info.scenario_id)
    if not isinstance(found, Scenario):
        raise ApiError(404, f"scenario {r.info.scenario_id!r} did not exist at {r.as_of}")
    return found


def scenario_summary(
    registry: RunRegistry, scenario_id: str, runs: Sequence[RunInfo]
) -> ScenarioSummary:
    latest = runs[0]
    scenario = registry.store(latest).objects.get(scenario_id)
    assert isinstance(scenario, Scenario)
    return ScenarioSummary(
        scenario_id=scenario_id,
        question=scenario.question,
        domain_tags=list(scenario.domain_tags),
        runs=[RunSummary(**r.summary(), run_clock=registry.clock(r)) for r in runs],
    )


def discovery_counts(targets: Sequence[ImpactTarget]) -> DiscoveryCounts | None:
    statuses = [t.metadata["discovery"] for t in targets if "discovery" in t.metadata]
    if not statuses:
        return None

    def state(s: object) -> str:
        return str(s.get("status")) if isinstance(s, dict) else str(s)

    dropped = sum(1 for s in statuses if state(s) == "dropped")
    return DiscoveryCounts(checked=len(statuses), kept=len(statuses) - dropped, dropped=dropped)


def scenario_detail(r: ReadAt) -> ScenarioDetail:
    view = r.store.objects.as_of(r.as_of)
    scenario = scenario_at(r)
    targets = view.query(ImpactTarget)
    return ScenarioDetail(
        meta=meta(r),
        scenario=scenario,
        drivers=view.query(DriverMarket),
        outcomes=view.query(Outcome),
        targets=targets,
        actors=view.query(ActorProfile),
        discovery=discovery_counts(targets),
    )


# ------------------------------------------------------------------ forecasts

NO_SHAPE = "no shape stored: a simple-method forecast, or a run written before phase 5a"


def forecast_out(f: Forecast) -> ForecastOut:
    estimated = f.status == "estimated"
    return ForecastOut(
        forecast_id=f.id,
        version=f.version,
        target_id=f.target_id,
        created_at=f.created_at,
        as_of=f.as_of,
        status=f.status,
        method=f.method,
        units=f.units,
        mean=f.mean,
        sd=f.sd,
        ci_low=f.ci_low,
        ci_high=f.ci_high,
        ci_level=f.ci_level,
        intervals=list(f.intervals) or None,
        shape=f.shape,
        shape_note=NO_SHAPE if estimated and f.shape is None else None,
        probabilities_used=dict(f.probabilities_used),
        probability_band_sd=dict(f.probability_band_sd) or None,
        held_estimates=dict(f.held_estimates) or None,
        input_estimate_ids=list(f.input_estimate_ids),
        market_evidence_refs=list(f.market_evidence_refs) or None,
        joint_model=f.joint_model,
        mc_draws=f.mc_draws,
    )


def current_forecasts(view: StoreView, target_id: str | None = None) -> list[Forecast]:
    found = view.query(Forecast, target_id=target_id) if target_id else view.query(Forecast)
    return sorted(found, key=lambda f: f.target_id)


def forecasts(r: ReadAt, target: str | None = None) -> ForecastList:
    view = r.store.objects.as_of(r.as_of)
    tid = target_id(view, target) if target else None
    return ForecastList(
        meta=meta(r), forecasts=[forecast_out(f) for f in current_forecasts(view, tid)]
    )


def target_id(view: StoreView, target: str) -> str:
    """A target given as its object id (``tgt_X``) or its own id (``X``)."""
    for t in view.query(ImpactTarget):
        if target in (t.id, t.target_id):
            return t.id
    raise ApiError(404, f"no target {target!r}")


# ------------------------------------------------------------------ matrix cells


def require_config(r: ReadAt) -> ScenarioConfig:
    cfg = scenario_config(r.info)
    if cfg is None:
        raise old_run("its scenario file is missing or has changed since the run")
    return cfg


@dataclass(frozen=True)
class CellsAt:
    """The aggregator's cells at ``as_of``, from exactly the inputs the forecaster reads."""

    drivers: list[Driver]
    targets: list[ImpactTarget]
    cells: dict[tuple[str, str], Cell]
    ci_level: float


def cells_at(view: StoreView, cfg: ScenarioConfig) -> CellsAt:
    """Mirror of ``Forecaster.update``'s inputs; probabilities are left out (all ``None``).

    The aggregator fills every cell before it looks at probabilities, so with none it returns
    the real cells (research prior, passed and accepted market evidence, held estimates) and runs
    no Monte Carlo. A test checks the cells against every stored forecast version's inputs.
    """
    _, drivers = _drivers(view)
    fcs = {f.target_id for f in view.query(Forecast)}
    targets = sorted((t for t in view.query(ImpactTarget) if t.id in fcs), key=lambda t: t.id)
    estimates = view.query(ImpactEstimate)
    held: list[Held] = []
    if cfg.verify.enabled:
        estimates, held = verified_inputs(view, estimates)
    estimates, held = hold_flagged(view, estimates, held)
    analysis = cfg.analysis
    bayes = None
    if analysis.aggregation == "bayesian":
        evidence = view.query(MarketEvidence)
        if cfg.verify.enabled:
            evidence = accepted_evidence(view, evidence)
        bayes = BayesInputs(
            bands={},
            joint=IndependentOutcomes(),
            market_evidence=evidence,
            mc_draws=analysis.mc_draws,
            neutral_prior_sd=analysis.neutral_prior_sd,
            min_prior_sd=analysis.min_prior_sd,
            shape=False,
            unpassed_prior=analysis.market_prior_from_unpassed,
        )
    stored = [f.ci_level for f in view.query(Forecast) if f.ci_level is not None]
    ci_level = stored[0] if stored else DEFAULT_CI_LEVEL
    agg = aggregate(
        scenario_id=cfg.scenario.id,
        as_of=view_time(view),
        targets=targets,
        drivers=drivers,
        probabilities={d.contract_id: None for d in drivers},
        estimates=estimates,
        claims={c.id: c for c in view.query(Claim)},
        ci_level=ci_level,
        aggregation=analysis.aggregation,
        bayes=bayes,
        held=held,
    )
    return CellsAt(drivers, targets, agg.cells, ci_level)


def view_time(view: StoreView) -> datetime:
    t = view.cutoff
    if t is None:
        raise ValueError("cells_at needs a point-in-time view")
    return t


def cell_out(c: Cell, ci_level: float) -> CellOut:
    lo = hi = None
    if c.status == "estimated" and c.mean is not None and c.sd is not None:
        z = NormalDist().inv_cdf(0.5 + ci_level / 2)
        lo, hi = c.mean - z * c.sd, c.mean + z * c.sd
    return CellOut(
        outcome_id=c.outcome_id,
        target_id=c.target_id,
        status=c.status,
        mean=c.mean if c.status == "estimated" else None,
        sd=c.sd if c.status == "estimated" else None,
        ci_low=lo,
        ci_high=hi,
        ci_level=ci_level if lo is not None else None,
        method=c.method,
        prior_mean=c.prior_mean,
        prior_sd=c.prior_sd,
        market_evidence_ref=c.market_evidence_ref,
        market_weight=c.market_weight,
        estimate_ids=list(c.estimate_ids),
        null_ids=list(c.null_ids) or None,
        pending_ids=list(c.pending_ids) or None,
        held=dict(c.held) or None,
        note=c.note,
    )


def matrix(r: ReadAt) -> MatrixOut:
    view = r.store.objects.as_of(r.as_of)
    at = cells_at(view, require_config(r))
    drivers = sorted(at.drivers, key=lambda d: d.target_scope is not None)  # stable: scoped last
    order = [o for d in drivers for o in (d.yes_outcome_id, d.no_outcome_id)]
    scopes = {d.contract_id: sorted(d.target_scope) for d in drivers if d.target_scope is not None}
    outcomes = {o.id: o for o in view.query(Outcome)}
    cells = [
        cell_out(at.cells[(oid, t.id)], at.ci_level)
        for oid in order
        for t in at.targets
        if (oid, t.id) in at.cells
    ]
    return MatrixOut(
        meta=meta(r),
        outcomes=[outcomes[o] for o in order if o in outcomes],
        targets=[t.id for t in at.targets],
        cells=cells,
        scopes=scopes or None,
    )
