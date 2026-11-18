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
    Claim,
    DriverMarket,
    Event,
    ForecastInterval,
    ForecastShape,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    Scenario,
    Verification,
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


# ------------------------------------------------------------------ evidence


class Span(Out):
    """Where a quoted span sits in its source text (character offsets, end exclusive)."""

    start: int
    end: int
    exact: bool  # False: found after normalising case and whitespace


class SourceRef(Out):
    source_id: str
    source_url: str
    title: str | None = None
    source_type: str | None = None
    published_at: datetime | None = None
    span: Span | None = None  # absent: the span is not in the text, or the text is not available


class ClaimOut(Out):
    """A stored claim and what became of it. ``rejected`` claims stay visible, with the reason."""

    claim: Claim
    status: Literal["accepted", "rejected"]
    rejected_because: list[str] | None = None  # the failing gate's reasons
    cited_by: list[str]  # estimate ids citing it at as_of
    source: SourceRef | None = None


class RefusedClaim(Out):
    """A claim a role tried to write and the tool refused, so it was never stored (rejected)."""

    status: Literal["rejected"] = "rejected"
    agent_id: str | None = None
    attempted_at: datetime
    source_id: str | None = None
    quoted_span: str | None = None
    text: str | None = None
    about: list[str] | None = None
    reason: str


class ClaimList(Out):
    meta: Meta
    claims: list[ClaimOut]
    refused: list[RefusedClaim]
    actors: list[ActorProfile]  # stance profiles at as_of


class ClaimDetail(Out):
    meta: Meta
    claim: ClaimOut
    versions: list[int]


class SourceSpan(Out):
    claim_id: str
    quoted_span: str
    status: Literal["accepted", "rejected"]
    span: Span | None = None


class SourceOut(Out):
    meta: Meta
    source_id: str
    source_url: str
    title: str
    source_type: str
    published_at: datetime
    actor_ids: list[str]
    text: str
    claims: list[SourceSpan]  # the claims quoting it, with their spans


# ------------------------------------------------------------------ lineage


class DirectiveOut(Out):
    """One orchestrator directive, summarised: the reason is the orchestrator's own words."""

    event_id: str
    round: int
    index: int
    kind: str
    status: str
    source: str
    instance_id: str | None = None
    role: str | None = None
    reason: str | None = None
    errors: list[str] | None = None
    created_at: datetime


class ToolCallOut(Out):
    """A tool call, summarised: no arguments, no result."""

    created_at: datetime
    role: str
    agent_id: str | None = None
    tool: str
    ok: bool
    error: str | None = None
    latency_ms: float
    as_of: datetime


class LLMCallOut(Out):
    """An LLM call, summarised: no prompt, no reply."""

    created_at: datetime
    role: str
    agent_id: str | None = None
    backend: str
    model: str | None = None
    ok: bool
    error: str | None = None
    latency_ms: float
    tokens_in: int | None = None
    tokens_out: int | None = None


class LineageOut(Out):
    """Everything behind one estimate version at ``as_of``."""

    meta: Meta
    estimate: ImpactEstimate
    versions: list[int]
    claims: list[ClaimOut]
    missing_claim_ids: list[str] | None = None
    market_evidence: list[MarketEvidence]  # latest per driver of the outcome, any status
    verifications: list[Verification]  # every review of this estimate, oldest first
    directives: list[DirectiveOut]  # those that started or steered the proposing instance
    events: list[Event]  # the events of those directives
    tool_calls: list[ToolCallOut]  # the proposing instance's estimate calls
    llm_calls: list[LLMCallOut]  # the proposing instance's LLM calls
    forecasts: list[str]  # "fct_<id>@v<n>" versions using it at as_of


Json = dict[str, Any]
