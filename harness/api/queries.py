"""The API's reads, as plain functions over one run store at one ``as_of`` (phase-5.md §5a).

Every object read goes through ``store.objects.as_of(as_of)`` and every log read keeps rows with
``created_at <= as_of`` (log rows carry the replay clock's time), so nothing after ``as_of`` is
returned. Determinism to code: the matrix cells are the aggregator's own cells (no new math).
"""

from __future__ import annotations

from collections.abc import Sequence

from harness.api.models import (
    DiscoveryCounts,
    Meta,
    RunSummary,
    ScenarioDetail,
    ScenarioSummary,
)
from harness.api.runs import ApiError, ReadAt, RunInfo, RunRegistry
from harness.core.models import ActorProfile, DriverMarket, ImpactTarget, Outcome, Scenario


def meta(r: ReadAt) -> Meta:
    return Meta(**r.meta())


def _scenario(r: ReadAt) -> Scenario:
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
    scenario = _scenario(r)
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
