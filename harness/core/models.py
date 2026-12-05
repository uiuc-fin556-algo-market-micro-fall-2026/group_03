"""The nine core objects, as immutable, versioned Pydantic models.

Every object carries ``id`` (type prefix + random hex), ``version`` (starts at 1),
``created_at`` (tz-aware UTC) and ``schema_version``. Objects are frozen: a change is a
new object made with :meth:`VersionedModel.next_version`, same ``id``, ``version + 1``.

This module holds no domain knowledge; scenario-specific meaning lives in configs.
See ``docs/phases/phase-1.md`` §1a and ``docs/design.md`` §5.
"""

from __future__ import annotations

import copy
from datetime import timedelta
from typing import Annotated, Any, ClassVar, Literal, Self
from uuid import uuid4

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)

from harness.core.timeutils import UtcDatetime

SCHEMA_VERSION = "1.0"


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be empty or whitespace")
    return value


NonBlankStr = Annotated[str, AfterValidator(_not_blank)]
Unit = Annotated[float, Field(ge=0.0, le=1.0)]
Status = Literal["estimated", "no_detectable_effect", "pending"]


class _Frozen(BaseModel):
    """Immutable, strict, no unknown fields, no NaN/inf."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)


# ------------------------------------------------------------------ shared base


class VersionedModel(_Frozen):
    """Base for every core object: identity, version chain and schema version."""

    ID_PREFIX: ClassVar[str] = ""
    _IDENTITY_FIELDS: ClassVar[frozenset[str]] = frozenset({"id", "version", "schema_version"})

    id: str
    version: int = Field(default=1, ge=1)
    created_at: UtcDatetime
    schema_version: str = SCHEMA_VERSION

    @classmethod
    def new_id(cls) -> str:
        # ASSUMPTION: random uuid4 ids; callers pass an explicit id when they need determinism.
        # See docs/decisions.md "Core object ids".
        return f"{cls.ID_PREFIX}{uuid4().hex}"

    @field_validator("id")
    @classmethod
    def _check_id(cls, value: str) -> str:
        if not value.startswith(cls.ID_PREFIX):
            raise ValueError(f"id must start with prefix {cls.ID_PREFIX!r}")
        rest = value[len(cls.ID_PREFIX) :]
        if not rest or any(ch.isspace() for ch in rest):
            raise ValueError(f"id must be {cls.ID_PREFIX!r} followed by a non-empty token")
        return value

    @field_validator("schema_version")
    @classmethod
    def _check_schema_version(cls, value: str) -> str:
        # ASSUMPTION: only the current schema version loads; see docs/decisions.md.
        if value != SCHEMA_VERSION:
            raise ValueError(
                f"schema_version {value!r} not supported (expected {SCHEMA_VERSION!r})"
            )
        return value

    def next_version(self, **changes: Any) -> Self:
        """Return a new, fully re-validated object: same ``id``, ``version + 1``.

        ``created_at`` must be passed (taken from a Clock), so replays are deterministic.
        """
        blocked = self._IDENTITY_FIELDS & changes.keys()
        if blocked:
            raise ValueError(f"next_version cannot change {sorted(blocked)}")
        # ASSUMPTION: created_at is required here, never read from the wall clock.
        # See docs/decisions.md "next_version requires created_at".
        if "created_at" not in changes:
            raise ValueError("next_version requires created_at (use clock.now())")
        data = {name: getattr(self, name) for name in type(self).model_fields}
        data = copy.deepcopy(data)
        data.update(changes)
        data["version"] = self.version + 1
        return type(self).model_validate(data)


# ------------------------------------------------------------------ value objects


class TriggerRules(_Frozen):
    """When a driver-probability move counts as an event.

    ASSUMPTION: defaults are placeholders for open question §16.2; see docs/decisions.md.
    """

    min_move_pts: float = Field(default=5.0, ge=0.0, le=100.0)  # probability points, 0-100
    window: timedelta = timedelta(hours=1)
    debounce: timedelta = timedelta(minutes=30)
    liquidity_floor: float = Field(default=0.0, ge=0.0)  # same units as quote volume
    heartbeat: timedelta = timedelta(hours=24)  # scheduled sweep interval (phase 3)
    # A forecast change is material past this many sds of the old forecast (phase 3d).
    material_mean_change: float = Field(default=0.5, ge=0.0)

    @field_validator("window")
    @classmethod
    def _positive_window(cls, value: timedelta) -> timedelta:
        if value <= timedelta(0):
            raise ValueError("window must be positive")
        return value

    @field_validator("heartbeat")
    @classmethod
    def _positive_heartbeat(cls, value: timedelta) -> timedelta:
        if value <= timedelta(0):
            raise ValueError("heartbeat must be positive")
        return value

    @field_validator("debounce")
    @classmethod
    def _non_negative_debounce(cls, value: timedelta) -> timedelta:
        if value < timedelta(0):
            raise ValueError("debounce must not be negative")
        return value


class Budget(_Frozen):
    """LLM usage caps.

    ``per_event`` / ``per_day`` are in tokens and ``max_llm_calls_per_event`` / ``_per_day`` in
    calls (phase 3: a replay checks them per event and per simulated day). The ``*_per_run`` and
    ``max_steps_per_role`` caps are what a single static run checks (phase 2).

    ASSUMPTION: defaults are placeholders for open question §16.3; see docs/decisions.md.
    """

    per_event: int = Field(default=50_000, gt=0)
    per_day: int = Field(default=1_000_000, gt=0)
    # LLM calls per event and per simulated day (phase 3e), next to the token caps above.
    max_llm_calls_per_event: int = Field(default=20, gt=0)
    max_llm_calls_per_day: int = Field(default=300, gt=0)
    max_llm_calls_per_run: int = Field(default=100, gt=0)
    max_tokens_per_run: int = Field(default=500_000, gt=0)
    max_steps_per_role: int = Field(default=12, gt=0)

    @model_validator(mode="after")
    def _event_within_day(self) -> Self:
        if self.per_event > self.per_day:
            raise ValueError("per_event must not exceed per_day")
        if self.max_llm_calls_per_event > self.max_llm_calls_per_day:
            raise ValueError("max_llm_calls_per_event must not exceed max_llm_calls_per_day")
        return self


class Resolution(_Frozen):
    """How and when a contract resolved."""

    value: Literal["yes", "no"]
    resolved_at: UtcDatetime


class PriceRef(_Frozen):
    """A price series window an estimate relies on: one ticker, ``start`` to ``end`` inclusive."""

    ticker: NonBlankStr
    start: UtcDatetime
    end: UtcDatetime

    @model_validator(mode="after")
    def _start_not_after_end(self) -> Self:
        if self.start > self.end:
            raise ValueError("start must not be after end")
        return self


class Stance(_Frozen):
    """One position an actor holds on a topic, backed by claims."""

    topic: NonBlankStr
    position: NonBlankStr
    claim_ids: list[str] = Field(default_factory=list)
    confidence: Unit


# ------------------------------------------------------------------ core objects


class Scenario(VersionedModel):
    """A research question and its configuration."""

    ID_PREFIX: ClassVar[str] = "scn_"

    question: NonBlankStr
    driver_market_ids: list[str] = Field(min_length=1)
    target_ids: list[str] = Field(default_factory=list)  # empty -> target discovery later
    trigger_rules: TriggerRules = Field(default_factory=TriggerRules)
    budget: Budget = Field(default_factory=Budget)
    domain_tags: list[str] = Field(default_factory=list)


class DriverMarket(VersionedModel):
    """A prediction-market contract that supplies an outcome probability over time."""

    ID_PREFIX: ClassVar[str] = "mkt_"

    contract_id: NonBlankStr
    venue: NonBlankStr
    title: NonBlankStr
    outcome_id: NonBlankStr
    resolves_at: UtcDatetime
    resolution: Resolution | None = None
    # 7c v3: the target ids this driver applies to; None = every target. A scoped driver is drawn
    # independently of every other driver. Left out of the stored form when None.
    target_scope: list[NonBlankStr] | None = None

    @model_serializer(mode="wrap")
    def _drop_unscoped(self, handler: SerializerFunctionWrapHandler) -> Any:
        data = handler(self)
        if isinstance(data, dict) and self.target_scope is None:
            data.pop("target_scope", None)
        return data


class Outcome(VersionedModel):
    """One discrete world state: contract_id -> yes/no, one entry or several (joint)."""

    ID_PREFIX: ClassVar[str] = "out_"

    label: NonBlankStr
    components: dict[str, bool] = Field(min_length=1)


class ActorProfile(VersionedModel):
    """An entity whose positions shape how an outcome transmits."""

    ID_PREFIX: ClassVar[str] = "act_"

    name: NonBlankStr
    kind: NonBlankStr
    stances: list[Stance] = Field(default_factory=list)


class ImpactTarget(VersionedModel):
    """Anything whose response the system estimates."""

    ID_PREFIX: ClassVar[str] = "tgt_"

    target_id: NonBlankStr
    kind: Literal["asset", "contract", "topic"]
    ticker: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Claim(VersionedModel):
    """One atomic, sourced statement. No source, no claim."""

    ID_PREFIX: ClassVar[str] = "clm_"

    text: NonBlankStr
    # ASSUMPTION: both source_id and source_url are required; see docs/decisions.md.
    source_id: NonBlankStr
    source_url: NonBlankStr
    quoted_span: NonBlankStr
    retrieved_at: UtcDatetime
    published_at: UtcDatetime
    confidence: Unit
    about: list[str] = Field(default_factory=list)
    # The agent instance that wrote it (e.g. "stance_researcher#1"); None if no agent did.
    created_by: NonBlankStr | None = None

    @model_validator(mode="after")
    def _published_not_after_retrieved(self) -> Self:
        if self.published_at > self.retrieved_at:
            raise ValueError("published_at must not be after retrieved_at")
        return self


def _check_numbers(status: str, values: dict[str, float | None]) -> None:
    """Numbers are required iff status is 'estimated', forbidden otherwise (null is a result)."""
    for name, value in values.items():
        if status == "estimated" and value is None:
            raise ValueError(f"{name} is required when status is 'estimated'")
        if status != "estimated" and value is not None:
            raise ValueError(f"{name} must be empty when status is {status!r}")


class ExposureFact(_Frozen):
    """A stated fact about how a target is exposed to a mechanism (phase 7c v2).

    It is NOT a Claim and never counts as a source: ``model_background`` is the model's general
    knowledge from before its training cutoff, labelled as such; ``entity_record`` restates the
    target's entity record (``entity_id``) in the dataset. An estimate that uses one must still
    cite a sourced claim for the mechanism (docs/decisions.md "7c v2: exposure reasoning").
    """

    kind: Literal["model_background", "entity_record"]
    text: NonBlankStr
    entity_id: str | None = None

    @model_validator(mode="after")
    def _entity(self) -> Self:
        if (self.kind == "entity_record") != bool(self.entity_id):
            raise ValueError("entity_id is required for entity_record and only for it")
        return self


class ImpactEstimate(VersionedModel):
    """The conditional effect of an outcome on a target, as a distribution."""

    ID_PREFIX: ClassVar[str] = "est_"

    outcome_id: NonBlankStr
    target_id: NonBlankStr
    status: Status
    mean: float | None = None
    sd: float | None = Field(default=None, gt=0.0)
    horizon: timedelta
    claim_ids: list[str] = Field(default_factory=list)
    price_refs: list[PriceRef] = Field(default_factory=list)
    method: NonBlankStr
    rationale: str | None = None  # why: the reason for a null, or the analyst's note
    created_by: NonBlankStr | None = None
    # Phase 7c v2: labelled, unsourced exposure facts the number also rests on. Left out of the
    # serialized form when empty, so estimates without them are stored exactly as before.
    exposure_basis: list[ExposureFact] = Field(default_factory=list)

    @model_serializer(mode="wrap")
    def _drop_empty_exposure(self, handler: SerializerFunctionWrapHandler) -> Any:
        data = handler(self)
        if isinstance(data, dict) and not self.exposure_basis:
            data.pop("exposure_basis", None)
        return data

    @field_validator("horizon")
    @classmethod
    def _positive_horizon(cls, value: timedelta) -> timedelta:
        if value <= timedelta(0):
            raise ValueError("horizon must be positive")
        return value

    @model_validator(mode="after")
    def _numbers_match_status(self) -> Self:
        _check_numbers(self.status, {"mean": self.mean, "sd": self.sd})
        if self.exposure_basis and (self.status != "estimated" or not self.claim_ids):
            raise ValueError("an exposure basis needs an estimated number and a cited claim")
        return self


EFFECT_UNITS = (
    "simple return over the estimate horizon, measured from just before the outcome is known"
)
ForecastMethod = Literal["simple", "bayesian", "bayesian_market_led", "bayesian_market_prior"]


class ForecastInterval(_Frozen):
    """One central interval of a Monte Carlo forecast."""

    level: float = Field(gt=0.0, lt=1.0)
    low: float
    high: float

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.low > self.high:
            raise ValueError("interval must satisfy low <= high")
        return self


class ForecastShape(_Frozen):
    """The binned Monte Carlo density of a forecast, for drawing its belief curve (phase 5a).

    ``density[i]`` (per unit of the effect) holds over ``[bin_edges[i], bin_edges[i+1])`` and the
    bins integrate to ``mass_in_range``. ``band_widening`` is the ``widening_level`` interval width
    with the probability bands over the width without them (None when that width is 0). Computed
    from the same draws as the forecast's numbers; see docs/decisions.md "Forecast shape".
    """

    bin_edges: list[float] = Field(min_length=2)
    density: list[Annotated[float, Field(ge=0.0)]] = Field(min_length=1)
    mass_in_range: Unit
    band_widening: float | None = Field(default=None, gt=0.0)
    widening_level: float = Field(gt=0.0, lt=1.0)

    @model_validator(mode="after")
    def _bins(self) -> Self:
        if len(self.density) != len(self.bin_edges) - 1:
            raise ValueError("density needs one value per bin (len(bin_edges) - 1)")
        if any(b <= a for a, b in zip(self.bin_edges, self.bin_edges[1:], strict=False)):
            raise ValueError("bin_edges must increase")
        return self


class Forecast(VersionedModel):
    """The probability-weighted effect on one target at ``as_of``, with its interval.

    ``method`` says how it was computed (docs/decisions.md "Bayesian combine" and "Monte Carlo
    forecast"): ``simple`` is phase 2's evidence-score weighting with a normal interval;
    ``bayesian`` combines research with market evidence and takes its intervals from Monte Carlo
    draws; ``bayesian_market_led`` is ``bayesian`` where passed market evidence filled a cell
    research left without a number (a wide neutral prior); ``bayesian_market_prior`` (7c v2.1) is
    ``bayesian`` where market evidence that did *not* pass was combined the same way, so every
    target with a beta gets a number (``no_detectable_label`` marks one that rests on nothing
    else). For the Monte Carlo methods
    ``ci_low``/``ci_high`` are the ``ci_level`` interval and ``intervals`` holds all of them; the
    mean of a bimodal mixture may lie outside a central interval. New fields have defaults, so
    older stored forecasts read as ``simple`` (``schema_version`` unchanged). ``shape`` (phase 5a)
    is the binned density of a Monte Carlo forecast; None for other forecasts and older stores.
    """

    ID_PREFIX: ClassVar[str] = "fct_"

    scenario_id: NonBlankStr
    as_of: UtcDatetime
    target_id: NonBlankStr
    status: Status
    mean: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    ci_level: float | None = Field(default=None, gt=0.0, lt=1.0)
    input_estimate_ids: list[str] = Field(default_factory=list)
    probabilities_used: dict[str, Unit] = Field(default_factory=dict)
    method: ForecastMethod = "simple"
    units: str = EFFECT_UNITS
    sd: float | None = Field(default=None, ge=0.0)
    intervals: list[ForecastInterval] = Field(default_factory=list)
    mc_draws: int | None = Field(default=None, ge=1)
    mc_seed: int | None = Field(default=None, ge=0)
    joint_model: str | None = None
    market_evidence_refs: list[str] = Field(default_factory=list)  # "mev_<...>@v<n>"
    probability_band_sd: dict[str, float] = Field(default_factory=dict)  # contract id -> sd
    # Phase 4d: estimates held back by the verifier panel, id -> "awaiting_review" (budget),
    # "escalated" (human review), "in_review" or (5g) "rejected" (a person rejected it in human
    # review). Shown as such, never as plain pending.
    held_estimates: dict[str, Literal["awaiting_review", "escalated", "in_review", "rejected"]] = (
        Field(default_factory=dict)
    )
    shape: ForecastShape | None = None  # phase 5a
    # 7c v2.1: the number rests only on market evidence that did not pass (blended with the
    # neutral prior); research and markets detected no effect. The label is kept next to the
    # number instead of replacing it. Left out of the stored form when False.
    no_detectable_label: bool = False

    @model_serializer(mode="wrap")
    def _drop_unlabelled(self, handler: SerializerFunctionWrapHandler) -> Any:
        data = handler(self)
        if isinstance(data, dict) and not self.no_detectable_label:
            data.pop("no_detectable_label", None)
        return data

    @model_validator(mode="after")
    def _numbers_match_status(self) -> Self:
        if self.no_detectable_label and (
            self.status != "estimated" or self.method != "bayesian_market_prior"
        ):
            raise ValueError("no_detectable_label is only for a bayesian_market_prior number")
        if self.shape is not None and (self.status != "estimated" or self.method == "simple"):
            raise ValueError("shape is only for an estimated Monte Carlo forecast")
        _check_numbers(
            self.status,
            {
                "mean": self.mean,
                "ci_low": self.ci_low,
                "ci_high": self.ci_high,
                "ci_level": self.ci_level,
            },
        )
        if self.status != "estimated" and (self.sd is not None or self.intervals):
            raise ValueError(f"sd and intervals must be empty when status is {self.status!r}")
        m, lo, hi = self.mean, self.ci_low, self.ci_high
        if lo is not None and hi is not None and lo > hi:
            raise ValueError("interval must satisfy ci_low <= ci_high")
        if self.method == "simple":
            if m is not None and lo is not None and hi is not None and not lo <= m <= hi:
                raise ValueError("interval must satisfy ci_low <= mean <= ci_high")
        elif self.status == "estimated":
            levels = {i.level: i for i in self.intervals}
            main = levels.get(self.ci_level) if self.ci_level is not None else None
            if main is None or (main.low, main.high) != (lo, hi):
                raise ValueError("ci_low/ci_high must be the ci_level entry of intervals")
            if self.sd is None or self.mc_draws is None or self.mc_seed is None:
                raise ValueError("a Monte Carlo forecast needs sd, mc_draws and mc_seed")
        return self


class Event(VersionedModel):
    """Any signal that triggers work."""

    ID_PREFIX: ClassVar[str] = "evt_"

    kind: Literal["market_move", "new_source", "heartbeat", "user_edit", "resolution"]
    occurred_at: UtcDatetime
    payload: dict[str, Any] = Field(default_factory=dict)


MARKET_BETA_UNITS = "return per 1.00 change in probability (= 100 points)"
MarketEvidenceStatus = Literal["passed", "no_detectable_market_evidence", "insufficient_data"]


class MarketEvidence(VersionedModel):
    """What price reactions say about one target and one driver at ``as_of`` (phase 4b).

    A tenth core object next to design §5's nine (docs/decisions.md "Market attributor"). Written
    by code (the attributor's quant step), one id per (target, driver), a new version per
    attribution. ``passed`` only when design §9's three conditions all hold; otherwise
    ``no_detectable_market_evidence`` (not "no effect") naming a failed condition, or
    ``insufficient_data``. ``beta`` is in :data:`MARKET_BETA_UNITS`; beta and se are kept as
    diagnostics whatever the status, but only ``passed`` evidence may be used (4c) or cited.
    """

    ID_PREFIX: ClassVar[str] = "mev_"

    target_id: NonBlankStr
    contract_id: NonBlankStr
    venue: NonBlankStr
    event_id: str | None = None  # the market_move that triggered it
    as_of: UtcDatetime
    lookback_start: UtcDatetime
    status: MarketEvidenceStatus
    move_past_threshold: bool
    residual_significant: bool | None = None
    placebo_clear: bool | None = None
    move_pts: float  # the triggering move, in probability points
    beta: float | None = None
    se: float | None = Field(default=None, gt=0.0)
    t: float | None = None
    p_value: float | None = Field(default=None, ge=0.0, le=1.0)
    beta_units: str = MARKET_BETA_UNITS
    n: int = Field(default=0, ge=0)
    se_method: str | None = None
    hac_lags: int | None = Field(default=None, ge=0)
    n_windows: int = Field(default=0, ge=0)
    window_starts: list[UtcDatetime] = Field(default_factory=list)
    excluded_windows: list[dict[str, Any]] = Field(default_factory=list)  # confounded bars
    placebo_p: float | None = Field(default=None, ge=0.0, le=1.0)
    placebo_n: int = Field(default=0, ge=0)
    # session 4f (defaults keep older records valid; schema_version unchanged)
    placebo_method: Literal["event_windows", "circular_shift"] = "event_windows"
    driver_controls: list[str] = Field(default_factory=list)  # other drivers in the regression
    control_betas: dict[str, float] = Field(default_factory=dict)
    # session 4g: Holm-Bonferroni across the targets of one attribution (None on older records)
    multiple_testing_clear: bool | None = None
    holm_p: float | None = Field(default=None, ge=0.0, le=1.0)
    family_size: int = Field(default=0, ge=0)
    family_rank: int = Field(default=0, ge=0)
    note: str | None = None
    created_by: NonBlankStr | None = None
    # 7c v2: the opening pass runs before any move, so the move condition is waived there only
    # (move_past_threshold still records False). Left out of the stored form when False.
    move_condition_waived: bool = False

    @model_serializer(mode="wrap")
    def _drop_unwaived(self, handler: SerializerFunctionWrapHandler) -> Any:
        data = handler(self)
        if isinstance(data, dict) and not self.move_condition_waived:
            data.pop("move_condition_waived", None)
        return data

    @field_validator("beta_units")
    @classmethod
    def _units(cls, value: str) -> str:
        if value != MARKET_BETA_UNITS:
            raise ValueError(f"beta_units must be {MARKET_BETA_UNITS!r}")
        return value

    @model_validator(mode="after")
    def _status_rules(self) -> Self:
        conds = (self.move_past_threshold, self.residual_significant, self.placebo_clear)
        if self.move_condition_waived and self.move_past_threshold:
            raise ValueError("move_condition_waived only applies when there was no move")
        if self.status == "passed":
            needed = conds[1:] if self.move_condition_waived else conds
            if not all(c is True for c in needed):
                raise ValueError("passed evidence needs all three conditions true")
            if self.multiple_testing_clear is False:
                raise ValueError("passed evidence cannot fail the multiple-testing condition")
            for name in ("beta", "se", "placebo_p"):
                if getattr(self, name) is None:
                    raise ValueError(f"passed evidence needs {name}")
        elif self.status == "no_detectable_market_evidence":
            counted = conds[1:] if self.move_condition_waived else conds
            if not any(c is False for c in (*counted, self.multiple_testing_clear)):
                raise ValueError("no_detectable_market_evidence must name a failed condition")
        elif not (self.note and self.note.strip()):
            raise ValueError("insufficient_data needs a note saying what is missing")
        return self


# ------------------------------------------------------------------ verification (phase 4d)

GateName = Literal[
    "point_in_time",
    "source_check",
    "operator_flag",  # phase 5e: cites no claim the operator flagged as wrong
    "rationale_ids",
    "overconfidence",
    "placebo",
    "honest_null",
    "reasoning_review",
    "double_estimate",
    "escalation",
    "human_review",  # phase 5g: a person's verdict on an escalation
    "exposure_basis",  # 7c v2: an estimate that rests on labelled exposure facts
]
GateStatus = Literal["pass", "fail", "flag", "skipped"]
# "rejected" (phase 5g): a person rejected the escalated version; final, never in the forecast
VerificationOutcome = Literal["accepted", "revise", "escalated", "awaiting_review", "rejected"]


class GateResult(_Frozen):
    """One gate's result for one review."""

    gate: GateName
    kind: Literal["code", "llm", "llm_and_code", "human"]
    status: GateStatus
    reasons: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class Verification(VersionedModel):
    """The verifier panel's review of one version of an estimate or market evidence (phase 4d).

    Id ``ver_<subject id>``; a new version per review (every estimate version
    and every revision round). Written by code; every gate's result is kept so the frontend can
    show why something did or did not reach the forecast. Only a subject version with an
    ``accepted`` review reaches the forecast. ``awaiting_review``: an LLM gate could not run for
    budget reasons (never shown as plain pending). ``escalated``: in the human review queue.
    See docs/decisions.md "Verifier panel".
    """

    ID_PREFIX: ClassVar[str] = "ver_"

    subject_id: NonBlankStr
    subject_version: int = Field(ge=1)
    subject_kind: Literal["estimate", "market_evidence"]
    target_id: NonBlankStr
    outcome_id: str | None = None
    proposed_by: str | None = None
    as_of: UtcDatetime
    event_id: str | None = None
    change: Literal["first", "status", "mean", "below_threshold", "market_evidence"]
    change_sd: float | None = None  # |mean change| in sds of the previous accepted version
    gates: list[GateResult] = Field(default_factory=list)
    outcome: VerificationOutcome
    reasons: list[str] = Field(default_factory=list)
    revision: int = Field(default=0, ge=0)
    double_estimate_sampled: bool = False
    double_estimate_id: str | None = None
    llm_calls: int = Field(default=0, ge=0)  # the judges' calls for this review
    rerun_llm_calls: int = Field(default=0, ge=0)  # the proposer's revision run after a 'revise'

    def gate(self, name: str) -> GateResult | None:
        for g in self.gates:
            if g.gate == name:
                return g
        return None


class ClaimFlag(VersionedModel):
    """An operator's flag on a claim as wrong (phase 5e). Id ``flg_<claim id without clm_>``.

    While ``active``, every estimate citing the claim is held out of the forecast (any version,
    including an older accepted one) and fails the ``operator_flag`` gate, so the verifier panel
    re-reviews it and sends it back to its proposer. Withdrawing a flag writes a new version with
    ``active=False``; the held estimates then pass that gate again. Written by code from an
    operator action; ``event_id`` is the ``user_edit`` event that recorded it.
    See docs/decisions.md "Operator actions".
    """

    ID_PREFIX: ClassVar[str] = "flg_"

    claim_id: NonBlankStr
    active: bool = True
    reason: NonBlankStr
    by: Literal["user"] = "user"
    event_id: str | None = None

    @staticmethod
    def id_for(claim_id: str) -> str:
        return f"flg_{claim_id.removeprefix('clm_')}"
