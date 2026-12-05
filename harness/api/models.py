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

from pydantic import BaseModel, ConfigDict, Field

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
    step_seconds: int | None = None  # the replay clock's step (run_manifest.json)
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
    default_run: str | None = None  # the run the frontend opens when the URL names none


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
    outcomes: list[Outcome]  # every-target drivers' outcomes first, then the scoped ones
    targets: list[str]
    cells: list[CellOut]
    # 7c v3: contract id -> the targets a scoped driver applies to; absent when none is scoped.
    # A target outside a scope has no cell for that driver (not exposed: not a null).
    scopes: dict[str, list[str]] | None = None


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


class CitedCell(Out):
    """An outcome x target cell whose estimate cites the claim (phase 5e: the card's chips)."""

    outcome_id: str
    target_id: str
    contract_id: str | None = None  # a single-driver outcome's contract
    outcome: Literal["yes", "no"] | None = None


class ClaimOut(Out):
    """A stored claim and what became of it. ``rejected`` claims stay visible, with the reason."""

    claim: Claim
    status: Literal["accepted", "rejected"]
    rejected_because: list[str] | None = None  # the failing gate's reasons
    cited_by: list[str]  # estimate ids citing it at as_of
    cells: list[CitedCell] = []  # the cells of those estimates (drivers and targets it is about)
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
    event_id: str | None = None  # None: the opening research pass (phase 5g)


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


# ------------------------------------------------------------------ changelog, activity


class ForecastNumbers(Out):
    """A forecast version's status and numbers inside a changelog entry (numbers only if any)."""

    version: int
    status: str
    method: str | None = None
    mean: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    ci_level: float | None = None


class ChangeOut(Out):
    target_id: str
    forecast_id: str
    from_version: int | None = None
    to_version: int
    kind: Literal["initial", "material", "minor"]
    reasons: list[str]
    old: ForecastNumbers | None = None
    new: ForecastNumbers


class ChangelogEntry(Out):
    """What changed after one event and why. ``what_changed`` is code; ``why`` says who wrote it."""

    id: str
    event_id: str
    created_at: datetime
    trigger: dict[str, Any]
    material: bool
    changes: list[ChangeOut]
    unchanged: list[str]
    what_changed: str
    why: str
    written_by: str
    links: dict[str, list[str]]


class ChangelogOut(Out):
    meta: Meta
    window_from: datetime | None = None  # exclusive
    window_to: datetime  # inclusive; never after as_of
    include_minor: bool
    entries: list[ChangelogEntry]
    # phase 5e: operator actions applied in the window (a budget change or a redirect changes no
    # forecast by itself, so it has no entry above; a flag's forecast changes do)
    operator_actions: list[OperatorActionOut] = []


class RouteOut(Out):
    status: str
    tags: list[str]
    merged_into: str | None = None
    reason: str | None = None


class ReviewOut(Out):
    """One verifier review, summarised: every gate's status, the outcome and its reasons."""

    verification_id: str
    version: int
    subject_id: str
    subject_version: int
    target_id: str
    outcome: str
    reasons: list[str]
    gates: dict[str, str]  # gate -> pass / fail / flag / skipped
    llm_calls: int


class EventActivity(Out):
    event: Event
    routes: list[RouteOut]  # an event can be routed more than once (a resume re-polls a step)
    directives: list[DirectiveOut]  # the directive reason is the orchestrator's own words
    reviews: list[ReviewOut]


class OpeningPassOut(Out):
    """The opening research pass (phase 5g): the run's LLM calls with no event (setup, planner,
    researchers, analysts and their review), counted so the timeline and the rail show it."""

    llm_calls: int
    failed_llm_calls: int
    tokens_in: int
    tokens_out: int
    roles: dict[str, int]  # LLM calls per role


class StepActivity(Out):
    """Everything that happened at one replay-clock time: events and the calls they caused."""

    at: datetime
    opening_pass: OpeningPassOut | None = None  # at the run's start only (phase 5g)
    events: list[EventActivity]
    tool_calls: list[ToolCallOut]
    llm_calls: list[LLMCallOut]
    tokens_in: int
    tokens_out: int


class DayBudget(Out):
    day: str
    clock_time: datetime
    events_seen: int
    events_handled: int
    llm_calls: int
    tokens: int
    degraded_at: datetime | None = None


class BudgetOut(Out):
    per_event_tokens: int
    per_day_tokens: int
    max_llm_calls_per_event: int
    max_llm_calls_per_day: int
    max_llm_calls_per_run: int
    max_tokens_per_run: int
    used_llm_calls: int  # at as_of
    used_tokens: int
    days: list[DayBudget]  # simulated days closed by as_of
    today: str  # the UTC date of as_of
    today_llm_calls: int
    today_tokens: int
    opening_pass_llm_calls: int = 0  # part of used_llm_calls (phase 5g)
    opening_pass_tokens: int = 0


class ActivityOut(Out):
    meta: Meta
    budget: BudgetOut
    steps: list[StepActivity]  # oldest first, within the requested window


class EscalationGate(Out):
    """A gate of the escalated review that did not pass, with its reasons in full."""

    gate: str
    kind: str
    status: str
    reasons: list[str]


class EscalationVerdict(Out):
    """A person's verdict on an escalation (phase 5g)."""

    decision: Literal["accept", "reject"]
    reason: str
    by: str
    at: datetime
    event_id: str | None = None


class EscalationOut(Out):
    id: str
    run_id: str
    scenario_id: str
    event_id: str
    reason: str
    links: list[str]
    status: str  # open / accepted / rejected / superseded (phase 5g), at as_of
    created_at: datetime
    # phase 5g: what it is about, why it was escalated, and whether accept is possible
    subject_id: str | None = None
    subject_version: int | None = None
    target_id: str | None = None
    outcome_id: str | None = None
    proposed_by: str | None = None
    gates: list[EscalationGate] = Field(default_factory=list)
    accept_refused: list[str] = Field(default_factory=list)  # code gates that failed
    verdict: EscalationVerdict | None = None


class EscalationList(Out):
    as_of: datetime | None = None  # the time asked for; each run's own clock limits it
    escalations: list[EscalationOut]


# ------------------------------------------------------------------ drivers


class QuotePoint(Out):
    ts: datetime
    p: float  # mid when there is a bid and an ask, else last
    bid: float | None = None
    ask: float | None = None


class VenueOdds(Out):
    """One venue's quotes for a driver, up to ``as_of``."""

    venue: str
    of_record: bool  # the venue the forecast uses
    p: float | None = None  # latest; absent: no usable quote yet
    method: Literal["mid", "last"] | None = None
    quote_ts: datetime | None = None
    bid: float | None = None
    ask: float | None = None
    spread: float | None = None
    volume: float | None = None
    p_7d_ago: float | None = None
    change_7d: float | None = None  # p - p_7d_ago, probability units; absent without both
    resolution: Literal["yes", "no"] | None = None  # once public at as_of
    resolved_at: datetime | None = None
    series: list[QuotePoint]  # hourly (the last quote of each hour), from series_from


class DriverMarker(Out):
    """A mark on a driver's chart: a market move past threshold or its resolution (run events), or
    a ``confounded`` window: a bar the attributor excluded because a market factor moved too, as
    recorded in the market evidence visible at ``as_of`` (it has no event id)."""

    event_id: str | None = None
    kind: str
    at: datetime
    venue: str | None = None
    p_before: float | None = None
    p_after: float | None = None
    value: str | None = None
    factor_id: str | None = None  # confounded: the factor that moved
    z: float | None = None  # confounded: its move in robust sds


class DriverOut(Out):
    driver: DriverMarket
    outcome_label: str | None = None
    probability_of_record: float | None = None  # what the forecast uses at as_of
    venues: list[VenueOdds]
    markers: list[DriverMarker]


class EventLabel(Out):
    """A short label on the odds chart (phase 5e) for an event the run handled: a new source (its
    title cut to a few words by code; the full title for hover) or a published result."""

    event_id: str
    kind: str  # new_source / resolution
    at: datetime
    label: str
    title: str
    contract_id: str | None = None  # resolution: its driver


class DriversOut(Out):
    meta: Meta
    series_from: datetime
    drivers: list[DriverOut]
    events: list[EventLabel] = []  # phase 5e: known at as_of, oldest first


# ------------------------------------------------------------------ evidence graph

NodeKind = Literal["source", "claim", "market_evidence", "outcome_estimate", "forecast"]


class GraphNode(Out):
    """One box. ``column``: 0 sources, 1 claims and market evidence, 2 outcome estimates,
    3 forecast.

    ``ref`` is the object to open (claim, source, market evidence ``mev_..@vN``, forecast
    ``fct_..@vN``; an outcome estimate's ids are in ``details``). ``details`` holds what the box
    shows; a value that does not exist is absent from it (a null estimate has no mean).
    """

    id: str
    kind: NodeKind
    column: int
    label: str
    status: str | None = None
    rejected: bool = False  # drawn in red, its links dashed
    ref: str | None = None
    details: dict[str, Any]


class GraphEdge(Out):
    source: str
    target: str
    kind: Literal["quotes", "cites", "combined", "not_used", "weighted"]
    rejected: bool = False
    weight: float | None = None  # "weighted": the outcome's probability in the forecast


class ArithmeticTerm(Out):
    outcome_id: str
    probability: float
    cell_status: str
    cell_mean: float | None = None  # absent unless estimated
    product: float | None = None  # probability x cell mean; absent for a null or pending cell
    note: str | None = None


class DriverArithmetic(Out):
    contract_id: str
    band_sd: float | None = None
    terms: list[ArithmeticTerm]
    contribution: float | None = None  # the sum of the products; absent when none exist


class ForecastArithmetic(Out):
    """Design §9 step 1 for this forecast version: sum over drivers of sum_o p(o) mu(o).

    ``analytic_mean`` is that sum; ``forecast_mean`` is the stored (Monte Carlo) mean, which the
    probability band can move slightly away from it. Both come from the cells the version used.
    """

    forecast_id: str
    version: int
    status: str
    method: str
    drivers: list[DriverArithmetic]
    analytic_mean: float | None = None
    forecast_mean: float | None = None
    note: str


class ScopedEstimate(Out):
    """One estimate behind a scoped driver's cell: the analyst's number and reasoning."""

    estimate_id: str
    outcome_id: str
    status: str
    mean: float | None = None
    sd: float | None = None
    method: str
    rationale: str | None = None
    claim_ids: list[str] = []
    created_by: str | None = None


class ScopedCell(Out):
    outcome_id: str
    label: str
    status: str
    mean: float | None = None  # absent unless estimated
    sd: float | None = None
    estimates: list[ScopedEstimate] = []


class ScopedDriverOut(Out):
    """7c v3: a driver that applies to some targets only, as it applies to this target: why
    (the scenario's exposure fact), its odds in the forecast, and its two cells with the
    estimates and reasoning behind them."""

    contract_id: str
    title: str
    exposure_fact: str | None = None  # absent if the scenario file no longer names it
    probability: float | None = None  # the yes outcome's probability in the current forecast
    cells: list[ScopedCell]


class GraphOut(Out):
    meta: Meta
    target_id: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    arithmetic: ForecastArithmetic | None = None  # absent before the first forecast
    scoped_drivers: list[ScopedDriverOut] | None = None  # 7c v3; absent when none applies


Json = dict[str, Any]


# ------------------------------------------------------------------ what-if picks (session 5d)


class WhatIfDriver(Out):
    """One driver as the what-if screen offers it: its market odds at ``as_of`` and, once its
    venue of record has published a result, that result (a pick may not contradict it)."""

    contract_id: str
    title: str
    label: str | None = None  # the yes outcome's label, as /drivers' outcome_label
    no_label: str | None = None  # the no outcome's label (the scenario's words, or "not: …")
    yes_outcome_id: str
    no_outcome_id: str
    p: float | None = None  # the venue of record's probability; absent with no quote yet
    resolved: Literal["yes", "no"] | None = None
    picked: Literal["yes", "no"] | None = None  # absent: at market odds
    scope: list[str] | None = None  # 7c v3: the targets a scoped driver applies to; absent: all


class WhatIfForecast(Out):
    """A forecast computed for the request and never stored (no id, no version)."""

    status: Literal["estimated", "no_detectable_effect", "pending"]
    mean: float | None = None
    sd: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    ci_level: float | None = None
    intervals: list[ForecastInterval] | None = None
    shape: ForecastShape | None = None
    probabilities_used: dict[str, float]


class PickEffect(Out):
    """One pick's part in one target. ``cell_*`` describe the picked outcome's cell (a null
    cell has its status and no mean). ``shift`` is the pick's exact share of the change in the
    mean under the additive model: picked cell - (p x yes cell + (1 - p) x no cell), a null cell
    counting as no effect in that arithmetic; absent when it is undefined (both cells null, a
    pending cell, or no market probability)."""

    contract_id: str
    picked: Literal["yes", "no"]
    outcome_id: str
    cell_status: Literal["estimated", "no_detectable_effect", "pending"]
    cell_mean: float | None = None
    cell_sd: float | None = None
    p_market: float | None = None
    shift: float | None = None


class RestsOn(Out):
    """How many of the picks the result rests on: the picked cells with a number, and those
    that are "no detectable effect" or still pending."""

    picks: int
    estimated: int
    no_detectable_effect: int
    pending: int


class WhatIfTarget(Out):
    target_id: str
    # 7c v3: picked drivers whose scope leaves this target out (no term: not counted in rests_on)
    not_exposed: list[str] | None = None
    picked: WhatIfForecast  # with the picks fixed
    market: WhatIfForecast  # every driver at its market odds (same seed: a clean difference)
    # picked.mean - market.mean, when both are estimated and some pick has a defined shift;
    # absent (never 0) when the picks have no detectable effect on this target
    change: float | None = None
    rests_on: RestsOn
    picks: list[PickEffect]


class DroppedPick(Out):
    contract_id: str
    resolved: Literal["yes", "no"]  # the published result the pick contradicted


class WhatIfOut(Out):
    meta: Meta
    horizon_days: float
    joint_model: str | None = None
    drivers: list[WhatIfDriver]
    targets: list[WhatIfTarget]
    dropped: list[DroppedPick] = []  # on_resolved=drop: picks left out (phase 5e)


# ------------------------------------------------------------------ operator actions (phase 5e)


class OperatorActionOut(Out):
    """An applied operator action, from its ``user_edit`` event in the run store."""

    event_id: str
    created_at: datetime  # the replay clock it was applied at
    action: str  # budget / redirect / flag_claim / withdraw_flag
    description: str
    reason: str
    by: str
    seq: int  # its command in control.sqlite
    details: dict[str, Any]  # the action's own fields (per_day, instance_id, claim_id, ...)
