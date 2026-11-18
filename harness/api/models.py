"""Response models of the API (phase-5.md §5a). Shared with the core models: objects the store
holds are returned as the core models themselves (``Claim``, ``MarketEvidence``, ``GateResult``…);
the models here wrap them with what a view needs.

**Null is a result.** Every response is serialised with ``exclude_none``: a value that does not
exist is absent, never ``null`` and never ``0``. A ``no_detectable_effect`` forecast or cell has a
``status`` (and a reason where there is one) and no ``mean`` field at all.

No model here holds a filesystem path, an environment value, a prompt or an LLM response.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from harness.core.models import (
    ActorProfile,
    DriverMarket,
    ForecastInterval,
    ForecastShape,
    ImpactTarget,
    Outcome,
    Scenario,
)


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Meta(Out):
    """Which run answered, and the time it answered for."""

    run_id: str
    scenario_id: str
    as_of: datetime  # the as_of used (the request's, limited to the run's clock)
    run_clock: datetime  # the last time the run reached


class RunSummary(Out):
    run_id: str
    scenario_id: str
    kind: str
    created_at: datetime
    start: str | None = None
    end: str | None = None
    step: str | None = None
    orchestrator: str | None = None
    finished: bool | None = None
    dataset_id: str | None = None
    run_clock: datetime


class ScenarioSummary(Out):
    scenario_id: str
    question: str
    domain_tags: list[str]
    runs: list[RunSummary]  # newest first; the first is the one /scenarios/{id} reads


class ScenarioList(Out):
    scenarios: list[ScenarioSummary]


class DiscoveryCounts(Out):
    """Target discovery, counted from the targets' ``metadata.discovery`` (design §3)."""

    checked: int
    kept: int
    dropped: int


class ScenarioDetail(Out):
    meta: Meta
    scenario: Scenario
    drivers: list[DriverMarket]
    outcomes: list[Outcome]
    targets: list[ImpactTarget]  # metadata holds name, mechanism, score, discovery status
    actors: list[ActorProfile]
    discovery: DiscoveryCounts | None = None  # absent: not a discovery run


class ForecastOut(Out):
    """One forecast version. Numbers only when ``status`` is ``estimated``."""

    forecast_id: str
    version: int
    target_id: str
    created_at: datetime
    as_of: datetime
    status: Literal["estimated", "no_detectable_effect", "pending"]
    method: str
    units: str
    mean: float | None = None
    sd: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    ci_level: float | None = None
    intervals: list[ForecastInterval] | None = None
    shape: ForecastShape | None = None
    shape_note: str | None = None  # why an estimated forecast has no shape
    probabilities_used: dict[str, float]
    probability_band_sd: dict[str, float] | None = None
    held_estimates: dict[str, str] | None = None
    input_estimate_ids: list[str]
    market_evidence_refs: list[str] | None = None
    joint_model: str | None = None
    mc_draws: int | None = None


class ForecastList(Out):
    meta: Meta
    forecasts: list[ForecastOut]


class CellOut(Out):
    """One outcome x target cell of the matrix, as the aggregator combines it at ``as_of``."""

    outcome_id: str
    target_id: str
    status: Literal["estimated", "no_detectable_effect", "pending"]
    mean: float | None = None
    sd: float | None = None
    ci_low: float | None = None  # the scenario's ci_level, normal around mean and sd
    ci_high: float | None = None
    ci_level: float | None = None
    method: str | None = None  # research / research_and_market / market_led
    prior_mean: float | None = None
    prior_sd: float | None = None
    market_evidence_ref: str | None = None
    market_weight: float | None = None
    estimate_ids: list[str]
    null_ids: list[str] | None = None
    pending_ids: list[str] | None = None
    held: dict[str, str] | None = None
    note: str | None = None


class MatrixOut(Out):
    meta: Meta
    outcomes: list[Outcome]
    targets: list[str]
    cells: list[CellOut]


Json = dict[str, Any]
