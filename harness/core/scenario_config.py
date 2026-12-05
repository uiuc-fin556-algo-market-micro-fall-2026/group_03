"""Load a Scenario config file (YAML) into a validated ``Scenario``.

File layout (unknown keys are rejected)::

    id: scn_<name>             # the Scenario id
    question: ...              # one sentence
    dataset: data/...          # dataset directory, as written (relative to the working directory)
    drivers: [CONTRACT_ID, ...]  # driver contract ids in the dataset, at least one
    driver_labels:             # optional (phase 5e): words for each outcome of a contract,
      CONTRACT_ID: {yes_label: ..., no_label: ...}  # used as the outcome labels; without them
        # the dataset's outcome label and "not: <it>" (plain yes/no keys would be YAML booleans)
    targets: [TICKER, ...]     # may be empty: target discovery
    trigger_rules: {...}       # optional, TriggerRules fields; durations as ISO 8601 ("PT1H")
    budget: {...}              # optional, Budget fields
    analysis: {...}            # optional, AnalysisSettings fields (phase 4)
    verify: {...}              # optional, VerifySettings fields (phase 4d)
    domain_tags: [...]         # optional
    research: {...}            # optional, ResearchSettings fields (how a research pass runs)

The YAML is converted to JSON and validated in Pydantic's strict JSON mode, so YAML's implicit
typing cannot slip through: ``1:00:00`` (which YAML reads as the integer 3600) is not a duration,
and an unquoted timestamp (which YAML reads as a naive datetime) is an error.

Domain words belong in the YAML files, never in this module.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from harness.core.models import (
    Budget,
    DriverMarket,
    ImpactTarget,
    NonBlankStr,
    Scenario,
    TriggerRules,
)
from harness.core.timeutils import ensure_utc


class ScenarioConfigError(ValueError):
    """A scenario file that cannot be read or does not validate. The message names the file."""


def _token(value: str) -> str:
    if not value or any(ch.isspace() for ch in value):
        raise ValueError(f"{value!r} must be non-empty with no whitespace")
    return value


Token = Annotated[str, AfterValidator(_token)]


def _unique(name: str, values: list[str]) -> None:
    seen = {v for v in values if values.count(v) > 1}
    if seen:
        raise ValueError(f"duplicate {name}: {sorted(seen)}")


class RoleTokenShares(BaseModel):
    """Share of ``max_tokens_per_run`` each role kind may spend in total (session 2e).

    ASSUMPTION: placeholder values; the rest (5%) is slack for calls already in flight.
    Each instance gets its kind's share divided by the number of instances of that kind.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    planner: float = Field(default=0.05, gt=0.0, le=1.0)
    stance_researcher: float = Field(default=0.35, gt=0.0, le=1.0)
    # phase 4d: 0.10 moved from the impact analysts to the verifier roles (reviewer + independent)
    impact_analyst: float = Field(default=0.40, gt=0.0, le=1.0)
    reporter: float = Field(default=0.05, gt=0.0, le=1.0)
    verifier: float = Field(default=0.10, gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _fits(self) -> Self:
        total = self.planner + self.stance_researcher + self.impact_analyst + self.reporter
        if total > 1.0 + 1e-9:
            raise ValueError(f"role token shares add up to {total:g}, more than 1")
        return self


class ResearchSettings(BaseModel):
    """How one research pass is run. Not part of the ``Scenario`` object.

    ASSUMPTION: defaults are placeholders; see docs/decisions.md "Scenario config: research
    settings". ``venue_of_record`` None means the first venue alphabetically (open question §16.1).
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    analyst_group_size: int = Field(default=4, ge=1)  # targets per impact analyst
    min_target_score: float = Field(
        default=0.5, ge=0.0, le=1.0
    )  # discovery: lower-scored targets are dropped
    horizon_days: float = Field(default=1.0, gt=0.0)  # one horizon for every estimate in a run
    venue_of_record: NonBlankStr | None = None
    keep_recent_results: int = Field(default=3, ge=1)  # tool-result turns sent in full (2e)
    role_token_shares: RoleTokenShares = Field(default_factory=RoleTokenShares)
    # Phase 7c v2 (docs/decisions.md "7c v2: exposure reasoning"). Off by default: a config
    # without them behaves exactly as before (real-replay-v1).
    # Analysts and independent analysts may combine a sourced claim with a labelled exposure fact
    # (tool propose_exposure_estimate), with sd >= max(exposure_min_sd_multiple * min_prior_sd,
    # |mean|).
    exposure_reasoning: bool = False
    exposure_min_sd_multiple: float = Field(default=2.0, gt=0.0)
    # Run the market attributor's code step once per driver in a replay's opening pass.
    opening_market_evidence: bool = False
    # Estimate tools expand a shortened claim id in the rationale (clm_017, clm_5_001) to the one
    # cited claim it names, then refuse a rationale that still fails the rationale_ids gate, so
    # the analyst fixes it in the same run instead of in review rounds (7c v2).
    repair_rationale_ids: bool = False
    # 7c v2.1 (docs/decisions.md "7c v2.1"). Off by default.
    # Analysts commit to a directional, wide estimate when a plausible mechanism exists, fix and
    # resubmit a refused proposal, and the panel does not flag a wide estimate for resting on one
    # source; the reasoning reviewer is told to accept a wide, honest estimate.
    commit_to_views: bool = False
    # Every document published before the opening pass is assigned to one stance researcher,
    # which reads it and writes claims for every sector or policy area in it; during a replay a
    # new document that names no profiled actor is routed to one researcher (by its doc id).
    stance_doc_coverage: bool = False
    # 7c v2.2 (docs/decisions.md "7c v2.2"). Off by default. propose_exposure_estimate widens an
    # sd below its floor to the floor and says so in its result, instead of refusing the call.
    exposure_widen_sd: bool = False


# Fields added after real-replay-v1; their defaults reproduce v1's behaviour.
POST_V1_RESEARCH_FIELDS = frozenset(
    {
        "exposure_reasoning",
        "exposure_min_sd_multiple",
        "opening_market_evidence",
        "repair_rationale_ids",
    }
)
# Fields added after real-replay-v2 (7c v2.1); their defaults reproduce v2's behaviour.
POST_V2_FIELDS: dict[str, frozenset[str]] = {
    "research": frozenset({"commit_to_views", "stance_doc_coverage"}),
    "analysis": frozenset({"market_prior_from_unpassed"}),
}
# Fields added after real-replay-v2.1 (7c v2.2); their defaults reproduce v2.1's behaviour.
POST_V2_1_FIELDS: dict[str, frozenset[str]] = {
    "research": frozenset({"exposure_widen_sd"}),
}


class AnalysisSettings(BaseModel):
    """Settings of the analysis tools (phase 4a). Not part of the ``Scenario`` object.

    ASSUMPTION: defaults are placeholders; see docs/decisions.md "Analysis tools". ``factor_ids``
    name the dataset's factor series used as controls (none: the regression tools refuse).
    ``hac_lags`` None means the Newey-West rule.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    factor_ids: list[NonBlankStr] = Field(default_factory=list)
    confound_factor_sd: float = Field(default=3.0, gt=0.0)
    placebo_windows: int = Field(default=1000, ge=10)  # 4g: 1000 so p can reach alpha / 8
    bootstrap_draws: int = Field(default=1000, ge=100)
    event_estimation_bars: int = Field(default=70, ge=10)
    event_window_bars: int = Field(default=3, ge=1)
    hac_lags: int | None = Field(default=None, ge=0)
    # Market attributor (phase 4b): significance level of the regression and the placebo
    # conditions, and the history it attributes on.
    attribution_alpha: float = Field(default=0.05, gt=0.0, lt=0.5)
    # 4f: None (default) = all history up to as_of. ASSUMPTION: a stable beta over the whole
    # history (true for the generator; revisit for real data in phase 7). A number cuts it.
    attribution_lookback_days: int | None = Field(default=None, ge=5)
    # 4g: multiple testing across the targets of one attribution. The rule is Holm; "bh"
    # (Benjamini-Hochberg) exists only for the post-hoc sensitivity analysis and is not adopted.
    multiple_testing: Literal["holm", "bh"] = "holm"
    # Aggregation (phase 4c; docs/decisions.md "Bayesian combine", "Probability band",
    # "Monte Carlo forecast", "Joint outcomes: Gaussian copula"). ``simple`` keeps phase 2.
    aggregation: Literal["simple", "bayesian"] = "simple"
    mc_draws: int = Field(default=20_000, ge=1_000)
    band_fallback_spread: float = Field(default=0.10, gt=0.0, le=1.0)  # probability, empty book
    neutral_prior_sd: float = Field(default=0.10, gt=0.0)  # return: market-led cells
    # return: floor on a research cell's sd when combined with passed market evidence. 0.02 is
    # a proposal from the 4c mis-specified-prior test (docs/decisions.md "Bayesian combine").
    min_prior_sd: float | None = Field(default=0.02, gt=0.0)
    copula_lookback_days: int = Field(default=60, ge=1)
    copula_min_obs: int = Field(default=48, ge=3)  # paired hourly logit changes
    # Phase 5a: store each Monte Carlo forecast's binned density (docs/decisions.md "Forecast
    # shape"). Off or on, every forecast number is the same.
    forecast_shape: bool = True
    # 7c v2.1: market evidence that did not pass (beta and se, not insufficient_data) is combined
    # with the research cells exactly like passed evidence, so a cell research left without a
    # number gets the neutral prior blended with it instead of staying null. Off: v2's rule
    # (only passed evidence is used).
    market_prior_from_unpassed: bool = False


class VerifySettings(BaseModel):
    """Verifier panel settings (phase 4d), the scenario's optional ``verify:`` section.

    ASSUMPTION: defaults are placeholders; see docs/decisions.md "Verifier panel". Changes are
    measured in sds of the previous accepted version of the same estimate. ``enabled`` is false by
    default so runs without the section behave as before 4d; the midterms scenarios turn it on.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    enabled: bool = False
    verify_threshold: float = Field(default=0.25, ge=0.0)  # sds: LLM gates above this
    double_estimate_min_change: float = Field(default=1.0, ge=0.0)  # sds: always double-check
    double_estimate_sample_rate: float = Field(default=0.2, ge=0.0, le=1.0)  # of the rest
    double_estimate_threshold: float = Field(default=2.0, gt=0.0)  # z of the disagreement
    min_independent_sources: int = Field(default=2, ge=1)
    max_revisions: int = Field(default=2, ge=0)
    escalate_change: float = Field(default=3.0, gt=0.0)  # sds
    high_confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    same_gate_failures: int = Field(default=3, ge=2)  # in a row -> escalate (design §10)


class DriverLabels(BaseModel):
    """Optional words for the two outcomes of one driver contract (phase 5e)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    yes_label: NonBlankStr
    no_label: NonBlankStr


class DriverScope(BaseModel):
    """The targets one driver applies to (7c v3), each with the fact that links it to the driver.

    A scoped driver gets cells, research and a forecast term only for these targets; every other
    target has no term for it (not a null: nothing). Its outcome is drawn independently of every
    other driver. A driver without a scope applies to every target, as before.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    targets: dict[Token, NonBlankStr] = Field(default_factory=dict)  # ticker -> exposure fact


class _ScenarioFile(BaseModel):
    """The shape of a scenario YAML file, before it becomes a ``Scenario``."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    id: NonBlankStr
    question: NonBlankStr
    dataset: NonBlankStr
    drivers: list[Token] = Field(min_length=1)
    driver_labels: dict[str, DriverLabels] = Field(default_factory=dict)
    driver_scopes: dict[str, DriverScope] = Field(default_factory=dict)  # 7c v3
    # 7c v3: dataset contracts that are not drivers but whose prices the agents are pointed to
    evidence_contracts: list[Token] = Field(default_factory=list)
    targets: list[Token] = Field(default_factory=list)
    trigger_rules: TriggerRules = Field(default_factory=TriggerRules)
    budget: Budget = Field(default_factory=Budget)
    domain_tags: list[NonBlankStr] = Field(default_factory=list)
    research: ResearchSettings = Field(default_factory=ResearchSettings)
    analysis: AnalysisSettings = Field(default_factory=AnalysisSettings)
    verify: VerifySettings = Field(default_factory=VerifySettings)

    @model_validator(mode="after")
    def _no_duplicates(self) -> Self:
        _unique("drivers", self.drivers)
        _unique("targets", self.targets)
        unknown = sorted(set(self.driver_labels) - set(self.drivers))
        if unknown:
            raise ValueError(f"driver_labels for contracts that are not drivers: {unknown}")
        unknown = sorted(set(self.driver_scopes) - set(self.drivers))
        if unknown:
            raise ValueError(f"driver_scopes for contracts that are not drivers: {unknown}")
        if len(self.driver_scopes) == len(self.drivers):
            raise ValueError("driver_scopes: at least one driver must apply to every target")
        if self.targets:
            for cid, sc in self.driver_scopes.items():
                outside = sorted(set(sc.targets) - set(self.targets))
                if outside:
                    raise ValueError(f"driver_scopes.{cid}: not targets of the scenario: {outside}")
        _unique("evidence_contracts", self.evidence_contracts)
        both = sorted(set(self.evidence_contracts) & set(self.drivers))
        if both:
            raise ValueError(f"evidence_contracts that are drivers: {both}")
        return self


@dataclass(frozen=True)
class ScenarioConfig:
    """A loaded scenario file: the ``Scenario`` object plus the run settings next to it."""

    scenario: Scenario
    dataset: Path
    driver_contract_ids: tuple[str, ...]
    target_tickers: tuple[str, ...]
    research: ResearchSettings
    source_path: Path
    config_hash: str  # sha256 hex of the file bytes, for the runs table
    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)
    verify: VerifySettings = field(default_factory=VerifySettings)
    driver_labels: dict[str, DriverLabels] = field(default_factory=dict)  # phase 5e, optional
    driver_scopes: dict[str, DriverScope] = field(default_factory=dict)  # 7c v3, optional
    evidence_contracts: tuple[str, ...] = ()  # 7c v3, optional


def driver_market_id(contract_id: str) -> str:
    """The DriverMarket id of a dataset contract.

    ASSUMPTION: one DriverMarket per contract, covering every venue that quotes it; which venue's
    price counts is the venue-of-record ASSUMPTION (open question §16.1). See docs/decisions.md
    "Scenario config: driver and target ids".
    """
    return f"{DriverMarket.ID_PREFIX}{contract_id}"


def target_id(ticker: str) -> str:
    """The ImpactTarget id of a dataset ticker."""
    return f"{ImpactTarget.ID_PREFIX}{ticker}"


class _UniqueKeyLoader(yaml.SafeLoader):
    """A safe loader that refuses duplicate mapping keys (plain ``safe_load`` keeps the last)."""


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    keys = [loader.construct_object(k, deep=True) for k, _ in node.value]
    dupes = sorted({str(k) for k in keys if keys.count(k) > 1})
    if dupes:
        raise ScenarioConfigError(f"duplicate key(s) {dupes}")
    return loader.construct_mapping(node, deep=True)


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


def _to_json(data: Any) -> str:
    def reject(value: Any) -> Any:
        if isinstance(value, datetime | date):
            raise ScenarioConfigError(
                f"unquoted timestamp {value!r}: YAML reads it without a time zone; quote it"
            )
        raise ScenarioConfigError(f"unsupported YAML value {value!r}")

    return json.dumps(data, default=reject)


def yaml_as_json(raw: bytes) -> str:
    """Strict YAML -> JSON text: no duplicate keys, no unquoted timestamps, safe loader only.

    Raises ``ScenarioConfigError`` (without a file name) for bad YAML. Shared by other config
    files (e.g. replay user-edit scripts) so they validate the same way.
    """
    try:
        data = yaml.load(raw, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
    except yaml.YAMLError as exc:
        raise ScenarioConfigError(f"not valid YAML: {exc}") from None
    return _to_json(data)


def load_scenario(path: Path, *, created_at: datetime) -> ScenarioConfig:
    """Read and validate the scenario file at ``path``.

    ``created_at`` comes from the caller's clock (never the wall clock inside), so loading the
    same file twice gives equal objects. Raises ``ScenarioConfigError`` for any bad file.
    """
    created_at = ensure_utc(created_at)
    raw = path.read_bytes()
    try:
        try:
            data = yaml.load(raw, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
        except yaml.YAMLError as exc:
            raise ScenarioConfigError(f"not valid YAML: {exc}") from None
        if not isinstance(data, dict):
            raise ScenarioConfigError("top level must be a mapping of keys to values")
        try:
            spec = _ScenarioFile.model_validate_json(_to_json(data))
            scenario = Scenario(
                id=spec.id,
                created_at=created_at,
                question=spec.question,
                driver_market_ids=[driver_market_id(c) for c in spec.drivers],
                target_ids=[target_id(t) for t in spec.targets],
                trigger_rules=spec.trigger_rules,
                budget=spec.budget,
                domain_tags=spec.domain_tags,
            )
        except ValidationError as exc:
            raise ScenarioConfigError(str(exc)) from None
    except ScenarioConfigError as exc:
        raise ScenarioConfigError(f"{path}: {exc}") from None
    return ScenarioConfig(
        scenario=scenario,
        dataset=Path(spec.dataset),
        driver_contract_ids=tuple(spec.drivers),
        target_tickers=tuple(spec.targets),
        research=spec.research,
        analysis=spec.analysis,
        verify=spec.verify,
        driver_labels=dict(spec.driver_labels),
        driver_scopes=dict(spec.driver_scopes),
        evidence_contracts=tuple(spec.evidence_contracts),
        source_path=path,
        config_hash=sha256(raw).hexdigest(),
    )


def with_budget_overrides(cfg: ScenarioConfig, overrides: dict[str, Any]) -> ScenarioConfig:
    """``cfg`` with some ``budget`` caps replaced (re-validated). The same as the replay
    script's ``--max-llm-calls`` / ``--max-tokens`` (scripts/run_static.py ``with_overrides``)."""
    if not overrides:
        return cfg
    budget = cfg.scenario.budget.model_validate({**cfg.scenario.budget.model_dump(), **overrides})
    return ScenarioConfig(
        **{**cfg.__dict__, "scenario": cfg.scenario.model_copy(update={"budget": budget})}
    )


def overridden_hash(raw: bytes, overrides: dict[str, Any]) -> str:
    """The run's config hash: sha256 of the file bytes, plus the overrides when there are any.
    The same as scripts/run_static.py ``config_hash``."""
    digest = sha256(raw)
    if overrides:
        digest.update(json.dumps(dict(overrides), sort_keys=True).encode())
    return digest.hexdigest()
