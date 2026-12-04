"""Core objects: versioning, immutability, UTC timestamps and the rules in phase-1.md §1a."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from harness.core.models import (
    MARKET_BETA_UNITS,
    SCHEMA_VERSION,
    ActorProfile,
    Budget,
    Claim,
    DriverMarket,
    Event,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    PriceRef,
    Resolution,
    Scenario,
    Stance,
    TriggerRules,
    VersionedModel,
)

T0 = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(days=1)
NAIVE = datetime(2026, 10, 1, 12, 0)


# ------------------------------------------------------------------ factories


def make_scenario(**kw: Any) -> Scenario:
    base: dict[str, Any] = dict(
        id="scn_test",
        created_at=T0,
        question="If outcome X happens, what happens to target Y?",
        driver_market_ids=["mkt_a"],
        target_ids=["tgt_a"],
        domain_tags=["test"],
    )
    return Scenario(**(base | kw))


def make_driver_market(**kw: Any) -> DriverMarket:
    base: dict[str, Any] = dict(
        id="mkt_test",
        created_at=T0,
        contract_id="C-1",
        venue="venue_a",
        title="Contract one",
        outcome_id="out_a",
        resolves_at=T1,
        resolution=Resolution(value="yes", resolved_at=T1),
    )
    return DriverMarket(**(base | kw))


def make_outcome(**kw: Any) -> Outcome:
    base: dict[str, Any] = dict(
        id="out_test", created_at=T0, label="A and B", components={"C-1": True, "C-2": False}
    )
    return Outcome(**(base | kw))


def make_actor(**kw: Any) -> ActorProfile:
    base: dict[str, Any] = dict(
        id="act_test",
        created_at=T0,
        name="Actor A",
        kind="person",
        stances=[Stance(topic="topic_1", position="supports", claim_ids=["clm_1"], confidence=0.7)],
    )
    return ActorProfile(**(base | kw))


def make_target(**kw: Any) -> ImpactTarget:
    base: dict[str, Any] = dict(
        id="tgt_test",
        created_at=T0,
        target_id="ASSET_A",
        kind="asset",
        ticker="AAA",
        metadata={"sector": "s1", "weight": 0.5},
    )
    return ImpactTarget(**(base | kw))


def make_claim(**kw: Any) -> Claim:
    base: dict[str, Any] = dict(
        id="clm_test",
        created_at=T1,
        text="Actor A supports topic 1.",
        source_id="doc_001",
        source_url="synthetic://doc_001",
        quoted_span="I fully support topic 1",
        retrieved_at=T1,
        published_at=T0,
        confidence=0.8,
        about=["act_test"],
    )
    return Claim(**(base | kw))


def make_estimate(**kw: Any) -> ImpactEstimate:
    base: dict[str, Any] = dict(
        id="est_test",
        created_at=T0,
        outcome_id="out_test",
        target_id="tgt_test",
        status="estimated",
        mean=0.02,
        sd=0.01,
        horizon=timedelta(days=5),
        claim_ids=["clm_test"],
        method="analog",
    )
    return ImpactEstimate(**(base | kw))


def make_forecast(**kw: Any) -> Forecast:
    base: dict[str, Any] = dict(
        id="fct_test",
        created_at=T0,
        scenario_id="scn_test",
        as_of=T0,
        target_id="tgt_test",
        status="estimated",
        mean=0.01,
        ci_low=-0.01,
        ci_high=0.03,
        ci_level=0.8,
        input_estimate_ids=["est_test"],
        probabilities_used={"out_test": 0.55},
    )
    return Forecast(**(base | kw))


def make_event(**kw: Any) -> Event:
    base: dict[str, Any] = dict(
        id="evt_test",
        created_at=T0,
        kind="market_move",
        occurred_at=T0,
        payload={"contract_id": "C-1", "delta_pts": 6.5},
    )
    return Event(**(base | kw))


def make_market_evidence(**kw: Any) -> MarketEvidence:
    base: dict[str, Any] = dict(
        id="mev_tgt_a_C",
        created_at=T0,
        target_id="tgt_a",
        contract_id="C",
        venue="VENUE_A",
        event_id="evt_market_move_C_x",
        as_of=T0,
        lookback_start=T0 - timedelta(days=60),
        status="passed",
        move_past_threshold=True,
        residual_significant=True,
        placebo_clear=True,
        move_pts=8.0,
        beta=-0.07,
        se=0.006,
        t=-11.7,
        p_value=1e-9,
        n=440,
        se_method="hac_hc3",
        hac_lags=5,
        n_windows=3,
        window_starts=[T0 - timedelta(days=3)],
        excluded_windows=[{"ts": "2026-07-15T15:30:00+00:00", "factor_id": "MKT", "z": 12.0}],
        placebo_p=0.005,
        placebo_n=200,
    )
    return MarketEvidence.model_validate(base | kw)


FACTORIES: dict[str, Callable[..., VersionedModel]] = {
    "Scenario": make_scenario,
    "DriverMarket": make_driver_market,
    "Outcome": make_outcome,
    "ActorProfile": make_actor,
    "ImpactTarget": make_target,
    "Claim": make_claim,
    "ImpactEstimate": make_estimate,
    "Forecast": make_forecast,
    "Event": make_event,
    "MarketEvidence": make_market_evidence,
}

EXPECTED_PREFIX = {
    "Scenario": "scn_",
    "DriverMarket": "mkt_",
    "Outcome": "out_",
    "ActorProfile": "act_",
    "ImpactTarget": "tgt_",
    "Claim": "clm_",
    "ImpactEstimate": "est_",
    "Forecast": "fct_",
    "Event": "evt_",
    "MarketEvidence": "mev_",
}

# Every top-level datetime field per object (nested ones are tested separately).
DATETIME_FIELDS = {
    "Scenario": ["created_at"],
    "DriverMarket": ["created_at", "resolves_at"],
    "Outcome": ["created_at"],
    "ActorProfile": ["created_at"],
    "ImpactTarget": ["created_at"],
    "Claim": ["created_at", "retrieved_at", "published_at"],
    "ImpactEstimate": ["created_at"],
    "Forecast": ["created_at", "as_of"],
    "Event": ["created_at", "occurred_at"],
    "MarketEvidence": ["created_at", "as_of", "lookback_start"],
}

all_objects = pytest.mark.parametrize("name", list(FACTORIES))


# ------------------------------------------------------------------ shared base


def test_all_core_objects_covered() -> None:
    assert len(FACTORIES) == 10  # design §5's nine, plus MarketEvidence (phase 4b)


@all_objects
def test_json_round_trip(name: str) -> None:
    obj = FACTORIES[name]()
    back = type(obj).model_validate_json(obj.model_dump_json())
    assert back == obj


@all_objects
def test_defaults_version_and_schema(name: str) -> None:
    obj = FACTORIES[name]()
    assert obj.version == 1
    assert obj.schema_version == SCHEMA_VERSION == "1.0"


@all_objects
def test_id_prefix(name: str) -> None:
    cls = type(FACTORIES[name]())
    assert EXPECTED_PREFIX[name] == cls.ID_PREFIX
    new = cls.new_id()
    assert new.startswith(cls.ID_PREFIX) and len(new) > len(cls.ID_PREFIX)
    assert cls.new_id() != new
    with pytest.raises(ValidationError, match="prefix"):
        FACTORIES[name](id="zzz_wrong")
    with pytest.raises(ValidationError):
        FACTORIES[name](id=cls.ID_PREFIX)  # prefix alone is not an id


@all_objects
def test_frozen(name: str) -> None:
    obj = FACTORIES[name]()
    with pytest.raises(ValidationError):
        obj.id = "other"  # type: ignore[misc]


@all_objects
def test_unknown_field_rejected(name: str) -> None:
    with pytest.raises(ValidationError):
        FACTORIES[name](surprise="x")


@all_objects
def test_unknown_schema_version_rejected(name: str) -> None:
    with pytest.raises(ValidationError, match="schema_version"):
        FACTORIES[name](schema_version="2.0")


@all_objects
def test_version_must_be_positive(name: str) -> None:
    with pytest.raises(ValidationError):
        FACTORIES[name](version=0)


@all_objects
def test_naive_datetimes_rejected(name: str) -> None:
    for field in DATETIME_FIELDS[name]:
        with pytest.raises(ValidationError, match="naive"):
            FACTORIES[name](**{field: NAIVE})


@all_objects
def test_naive_datetime_rejected_from_json(name: str) -> None:
    obj = FACTORIES[name]()
    raw = obj.model_dump_json().replace('"2026-10-01T12:00:00Z"', '"2026-10-01T12:00:00"')
    assert raw != obj.model_dump_json()
    with pytest.raises(ValidationError, match="naive"):
        type(obj).model_validate_json(raw)


def test_nested_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError, match="naive"):
        Resolution(value="no", resolved_at=NAIVE)


def test_non_utc_datetime_normalised() -> None:
    plus_five = timezone(timedelta(hours=5))
    ev = make_event(occurred_at=datetime(2026, 10, 1, 17, 0, tzinfo=plus_five))
    assert ev.occurred_at == T0
    assert ev.occurred_at.tzinfo is UTC


def test_created_at_is_required() -> None:
    with pytest.raises(ValidationError, match="created_at"):
        Event(id="evt_x", kind="heartbeat", occurred_at=T0)  # type: ignore[call-arg]


def test_strict_types() -> None:
    with pytest.raises(ValidationError):
        make_claim(confidence="0.8")


def test_nan_rejected() -> None:
    with pytest.raises(ValidationError):
        make_estimate(mean=float("nan"))


@given(
    st.datetimes(min_value=datetime(1971, 1, 1), max_value=datetime(2099, 1, 1)),
    st.integers(min_value=-23 * 60, max_value=23 * 60),
)
def test_round_trip_any_aware_timestamp(naive: datetime, offset_min: int) -> None:
    aware = naive.replace(tzinfo=timezone(timedelta(minutes=offset_min)))
    ev = make_event(occurred_at=aware, created_at=aware)
    assert ev.occurred_at == aware
    assert ev.occurred_at.tzinfo is UTC
    assert Event.model_validate_json(ev.model_dump_json()) == ev


# ------------------------------------------------------------------ next_version


def test_next_version_increments_and_keeps_id() -> None:
    est = make_estimate()
    est2 = est.next_version(created_at=T1, mean=0.03)
    assert est2.id == est.id
    assert est2.version == 2
    assert est2.mean == 0.03
    assert est2.created_at == T1
    assert est2.schema_version == est.schema_version
    assert est2.next_version(created_at=T1).version == 3


def test_next_version_leaves_original_unchanged() -> None:
    sc = make_scenario()
    sc2 = sc.next_version(created_at=T1, target_ids=["tgt_a", "tgt_b"])
    assert sc.version == 1
    assert sc.target_ids == ["tgt_a"]
    assert sc2.target_ids == ["tgt_a", "tgt_b"]


def test_next_version_does_not_share_mutable_state() -> None:
    sc = make_scenario()
    sc2 = sc.next_version(created_at=T1)
    sc2.target_ids.append("tgt_z")
    assert sc.target_ids == ["tgt_a"]


def test_next_version_revalidates() -> None:
    est = make_estimate()
    with pytest.raises(ValidationError):
        est.next_version(created_at=T1, status="no_detectable_effect")  # mean/sd still set
    with pytest.raises(ValidationError, match="naive"):
        est.next_version(created_at=NAIVE)
    with pytest.raises(ValidationError):
        est.next_version(created_at=T1, not_a_field=1)


def test_next_version_null_transition_works() -> None:
    est = make_estimate()
    null = est.next_version(created_at=T1, status="no_detectable_effect", mean=None, sd=None)
    assert null.status == "no_detectable_effect"
    assert null.mean is None and null.sd is None


@pytest.mark.parametrize("field", ["id", "version", "schema_version"])
def test_next_version_refuses_identity_fields(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        make_event().next_version(created_at=T1, **{field: "x"})


def test_next_version_requires_created_at() -> None:
    with pytest.raises(ValueError, match="created_at"):
        make_event().next_version(payload={})


# ------------------------------------------------------------------ Scenario


def test_scenario_defaults() -> None:
    sc = Scenario(id="scn_x", created_at=T0, question="q?", driver_market_ids=["mkt_a"])
    assert sc.target_ids == []  # empty -> discovery later
    assert sc.domain_tags == []
    assert sc.trigger_rules == TriggerRules()
    assert sc.budget == Budget()


def test_scenario_needs_question_and_driver() -> None:
    with pytest.raises(ValidationError):
        make_scenario(question="   ")
    with pytest.raises(ValidationError):
        make_scenario(driver_market_ids=[])


def test_trigger_rules_heartbeat() -> None:
    assert TriggerRules().heartbeat == timedelta(hours=24)
    assert TriggerRules(heartbeat=timedelta(hours=6)).heartbeat == timedelta(hours=6)
    with pytest.raises(ValidationError):
        TriggerRules(heartbeat=timedelta(0))


def test_trigger_rules_defaults_and_bounds() -> None:
    tr = TriggerRules()
    assert tr.min_move_pts == 5.0
    assert tr.window == timedelta(hours=1)
    assert tr.debounce == timedelta(minutes=30)
    assert tr.liquidity_floor == 0.0
    with pytest.raises(ValidationError):
        TriggerRules(min_move_pts=-1.0)
    with pytest.raises(ValidationError):
        TriggerRules(min_move_pts=101.0)
    with pytest.raises(ValidationError):
        TriggerRules(window=timedelta(0))
    with pytest.raises(ValidationError):
        TriggerRules(debounce=timedelta(seconds=-1))
    with pytest.raises(ValidationError):
        TriggerRules(liquidity_floor=-1.0)


def test_budget_defaults_and_bounds() -> None:
    b = Budget()
    assert (b.per_event, b.per_day) == (50_000, 1_000_000)
    with pytest.raises(ValidationError):
        Budget(per_event=0)
    with pytest.raises(ValidationError):
        Budget(per_event=10, per_day=5)


def test_budget_run_caps_defaults_and_bounds() -> None:
    b = Budget()
    assert (b.max_llm_calls_per_run, b.max_tokens_per_run, b.max_steps_per_role) == (
        100,
        500_000,
        12,
    )
    for name in ("max_llm_calls_per_run", "max_tokens_per_run", "max_steps_per_role"):
        with pytest.raises(ValidationError):
            Budget(**{name: 0})


# ------------------------------------------------------------------ DriverMarket / Outcome


def test_driver_market_unresolved_allowed() -> None:
    assert make_driver_market(resolution=None).resolution is None


def test_resolution_value_is_yes_or_no() -> None:
    with pytest.raises(ValidationError):
        Resolution(value="maybe", resolved_at=T1)  # type: ignore[arg-type]


def test_outcome_simple_and_joint() -> None:
    assert make_outcome(components={"C-1": True}).components == {"C-1": True}
    assert len(make_outcome().components) == 2
    with pytest.raises(ValidationError):
        make_outcome(components={})


# ------------------------------------------------------------------ ActorProfile / ImpactTarget


def test_stance_confidence_bounds() -> None:
    with pytest.raises(ValidationError):
        Stance(topic="t", position="p", claim_ids=[], confidence=1.5)


def test_target_kind_and_optional_ticker() -> None:
    assert make_target(kind="topic", ticker=None).ticker is None
    with pytest.raises(ValidationError):
        make_target(kind="other")


# ------------------------------------------------------------------ Claim (no source, no claim)


@pytest.mark.parametrize("field", ["quoted_span", "source_id", "source_url", "text"])
def test_claim_requires_non_blank_source_fields(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        make_claim(**{field: ""})
    with pytest.raises(ValidationError, match=field):
        make_claim(**{field: "   "})


@pytest.mark.parametrize("field", ["quoted_span", "source_id", "source_url", "retrieved_at"])
def test_claim_missing_source_field_rejected(field: str) -> None:
    data = make_claim().model_dump()
    del data[field]
    with pytest.raises(ValidationError, match=field):
        Claim.model_validate(data)


def test_claim_published_after_retrieved_rejected() -> None:
    with pytest.raises(ValidationError, match="published_at"):
        make_claim(published_at=T1, retrieved_at=T0)


def test_claim_confidence_bounds() -> None:
    with pytest.raises(ValidationError):
        make_claim(confidence=-0.1)
    with pytest.raises(ValidationError):
        make_claim(confidence=1.1)


# ------------------------------------------------------------ ImpactEstimate (null is a result)


@pytest.mark.parametrize("status", ["no_detectable_effect", "pending"])
def test_estimate_non_estimated_cannot_carry_numbers(status: str) -> None:
    ok = make_estimate(status=status, mean=None, sd=None)
    assert ok.mean is None and ok.sd is None
    with pytest.raises(ValidationError, match="mean"):
        make_estimate(status=status, mean=0.0, sd=None)
    with pytest.raises(ValidationError, match="sd"):
        make_estimate(status=status, mean=None, sd=0.01)


def test_estimate_estimated_requires_mean_and_sd() -> None:
    with pytest.raises(ValidationError, match="mean"):
        make_estimate(mean=None)
    with pytest.raises(ValidationError, match="sd"):
        make_estimate(sd=None)
    with pytest.raises(ValidationError):
        make_estimate(sd=0.0)


def test_estimate_status_values() -> None:
    with pytest.raises(ValidationError):
        make_estimate(status="zero")


def test_estimate_horizon_positive() -> None:
    with pytest.raises(ValidationError):
        make_estimate(horizon=timedelta(0))


def test_null_estimate_json_has_no_zero() -> None:
    null = make_estimate(status="no_detectable_effect", mean=None, sd=None)
    dumped = null.model_dump()
    assert dumped["mean"] is None and dumped["sd"] is None


def test_claim_and_estimate_created_by_optional() -> None:
    assert make_claim().created_by is None
    assert make_claim(created_by="stance_researcher#1").created_by == "stance_researcher#1"
    assert make_estimate(created_by="impact_analyst#2").created_by == "impact_analyst#2"
    with pytest.raises(ValidationError):
        make_claim(created_by="  ")


def test_estimate_price_refs_and_rationale() -> None:
    ref = PriceRef(ticker="AAA", start=T0, end=T1)
    est = make_estimate(claim_ids=[], price_refs=[ref], rationale="the price moved with the driver")
    assert est.price_refs == [ref]
    assert est.rationale == "the price moved with the driver"
    assert make_estimate().price_refs == [] and make_estimate().rationale is None
    null = make_estimate(status="no_detectable_effect", mean=None, sd=None, rationale="no evidence")
    assert null.rationale == "no evidence"


def test_price_ref_window_rules() -> None:
    with pytest.raises(ValidationError, match="start"):
        PriceRef(ticker="AAA", start=T1, end=T0)
    with pytest.raises(ValidationError):
        PriceRef(ticker="AAA", start=NAIVE, end=T1)
    with pytest.raises(ValidationError):
        PriceRef(ticker=" ", start=T0, end=T1)
    assert PriceRef(ticker="AAA", start=T0, end=T0).start == T0


# ------------------------------------------------------------------ Forecast


NUMERIC = ["mean", "ci_low", "ci_high", "ci_level"]


@pytest.mark.parametrize("status", ["no_detectable_effect", "pending"])
def test_forecast_non_estimated_cannot_carry_numbers(status: str) -> None:
    empty = {f: None for f in NUMERIC}
    assert make_forecast(status=status, **empty).mean is None
    for field in NUMERIC:
        with pytest.raises(ValidationError, match=field):
            make_forecast(status=status, **(empty | {field: 0.5}))


@pytest.mark.parametrize("field", NUMERIC)
def test_forecast_estimated_requires_all_numbers(field: str) -> None:
    with pytest.raises(ValidationError, match=field):
        make_forecast(**{field: None})


def test_forecast_interval_must_contain_mean() -> None:
    with pytest.raises(ValidationError):
        make_forecast(mean=0.05)  # above ci_high
    with pytest.raises(ValidationError):
        make_forecast(ci_low=0.03, ci_high=-0.01)


@pytest.mark.parametrize("level", [0.0, 1.0, 1.2, -0.5])
def test_forecast_ci_level_open_unit_interval(level: float) -> None:
    with pytest.raises(ValidationError):
        make_forecast(ci_level=level)


def test_forecast_probabilities_in_unit_interval() -> None:
    with pytest.raises(ValidationError):
        make_forecast(probabilities_used={"out_test": 1.2})


# ------------------------------------------------------------------ Event


def test_event_kinds() -> None:
    for kind in ["market_move", "new_source", "heartbeat", "user_edit", "resolution"]:
        assert make_event(kind=kind).kind == kind
    with pytest.raises(ValidationError):
        make_event(kind="other")


# ------------------------------------------------------------------ MarketEvidence (4b)


def test_market_evidence_labels_beta_units() -> None:
    m = make_market_evidence()
    assert (
        m.beta_units == MARKET_BETA_UNITS == "return per 1.00 change in probability (= 100 points)"
    )
    with pytest.raises(ValidationError, match="beta_units"):
        make_market_evidence(beta_units="bps per point")


def test_passed_evidence_needs_every_condition_and_its_numbers() -> None:
    with pytest.raises(ValidationError, match="all three"):
        make_market_evidence(placebo_clear=False)
    for missing in ("beta", "se", "placebo_p"):
        with pytest.raises(ValidationError, match=missing):
            make_market_evidence(**{missing: None})


def test_no_detectable_market_evidence_names_a_failed_condition() -> None:
    m = make_market_evidence(status="no_detectable_market_evidence", placebo_clear=False)
    assert m.beta is not None  # numbers stay as diagnostics
    with pytest.raises(ValidationError, match="failed"):
        make_market_evidence(status="no_detectable_market_evidence")


def test_the_opening_pass_waiver_replaces_only_the_move_condition() -> None:
    """7c v2: the move is still recorded (False); the other conditions are still needed."""
    m = make_market_evidence(move_past_threshold=False, move_condition_waived=True)
    assert m.status == "passed" and m.model_dump()["move_condition_waived"] is True
    with pytest.raises(ValidationError, match="all three"):
        make_market_evidence(move_past_threshold=False)
    with pytest.raises(ValidationError, match="all three"):
        make_market_evidence(
            move_past_threshold=False, move_condition_waived=True, placebo_clear=False
        )
    with pytest.raises(ValidationError, match="no move"):
        make_market_evidence(move_condition_waived=True)
    with pytest.raises(ValidationError, match="failed"):
        make_market_evidence(
            status="no_detectable_market_evidence",
            move_past_threshold=False,
            move_condition_waived=True,
        )


def test_an_unwaived_record_is_stored_as_before() -> None:
    assert "move_condition_waived" not in make_market_evidence().model_dump()
    assert "move_condition_waived" not in make_market_evidence().model_dump_json()


def test_insufficient_data_may_have_no_numbers() -> None:
    m = make_market_evidence(
        status="insufficient_data",
        residual_significant=None,
        placebo_clear=None,
        beta=None,
        se=None,
        t=None,
        p_value=None,
        placebo_p=None,
        placebo_n=0,
        n=0,
        n_windows=0,
        window_starts=[],
        note="regression: 4 rows for 6 parameters",
    )
    assert m.beta is None
    with pytest.raises(ValidationError, match="note"):
        make_market_evidence(
            status="insufficient_data", residual_significant=None, placebo_clear=None
        )


# ---------------------------------------------------------- 7c v2.1: no detectable effect label


def _market_prior_forecast(**kw: Any) -> Forecast:
    from harness.core.models import ForecastInterval

    return make_forecast(
        method="bayesian_market_prior",
        sd=0.1,
        mc_draws=1000,
        mc_seed=1,
        intervals=[ForecastInterval(level=0.8, low=-0.01, high=0.03)],
        **kw,
    )


def test_no_detectable_label_sits_next_to_a_market_prior_number() -> None:
    f = _market_prior_forecast(no_detectable_label=True)
    assert f.status == "estimated" and f.mean == 0.01
    assert f.model_dump()["no_detectable_label"] is True


def test_no_detectable_label_only_on_a_market_prior_number() -> None:
    with pytest.raises(ValidationError):
        make_forecast(no_detectable_label=True)  # simple method
    with pytest.raises(ValidationError):
        make_forecast(
            status="no_detectable_effect",
            mean=None,
            ci_low=None,
            ci_high=None,
            ci_level=None,
            no_detectable_label=True,
        )


def test_an_unlabelled_forecast_is_stored_as_before() -> None:
    assert "no_detectable_label" not in make_forecast().model_dump()
    assert "no_detectable_label" not in _market_prior_forecast().model_dump_json()
