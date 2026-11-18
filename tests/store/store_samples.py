"""Sample core objects for the store tests (imported by bare name, like tests/data/fixture.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from harness.core.models import (
    ActorProfile,
    Claim,
    ClaimFlag,
    DriverMarket,
    Event,
    Forecast,
    GateResult,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    PriceRef,
    Resolution,
    Scenario,
    Stance,
    Verification,
    VersionedModel,
)
from harness.store import (
    ChangelogRecord,
    DirectiveRecord,
    EscalationRecord,
    LLMCallRecord,
    RouteRecord,
    RunRecord,
    TargetChange,
    ToolCallRecord,
)

SCENARIO_ID = "scn_test"
T0 = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)
T2 = T0 + timedelta(hours=2)
T3 = T0 + timedelta(hours=3)


def sample_objects() -> list[VersionedModel]:
    """One instance of each core object type (design §5's nine plus MarketEvidence)."""
    return [
        Scenario(
            id=SCENARIO_ID,
            created_at=T0,
            question="If outcome X happens, what happens to target Y?",
            driver_market_ids=["mkt_c1"],
            target_ids=["tgt_a"],
            domain_tags=["test"],
        ),
        DriverMarket(
            id="mkt_c1",
            created_at=T0,
            contract_id="C1",
            venue="VENUE_A",
            title="Contract one",
            outcome_id="out_c1",
            resolves_at=T3,
            resolution=Resolution(value="yes", resolved_at=T3),
        ),
        Outcome(id="out_c1", created_at=T0, label="C1 yes", components={"C1": True}),
        ActorProfile(
            id="act_a",
            created_at=T0,
            name="Actor A",
            kind="person",
            stances=[Stance(topic="t1", position="supports", claim_ids=["clm_a"], confidence=0.7)],
        ),
        ImpactTarget(
            id="tgt_a",
            created_at=T0,
            target_id="A",
            kind="asset",
            ticker="AAA",
            metadata={"sector": "s1", "share": 0.4},
        ),
        Claim(
            id="clm_a",
            created_at=T0,
            text="Actor A supports t1.",
            source_id="doc_1",
            source_url="https://example.test/doc_1",
            quoted_span="I support t1",
            retrieved_at=T0,
            published_at=T0 - timedelta(days=1),
            confidence=0.8,
            about=["act_a"],
            created_by="stance_researcher#1",
        ),
        ImpactEstimate(
            id="est_null",
            created_at=T0,
            outcome_id="out_c1",
            target_id="tgt_a",
            status="no_detectable_effect",
            horizon=timedelta(days=1),
            method="analyst",
            created_by="impact_analyst#1",
            rationale="no source links the outcome to the target",
        ),
        Forecast(
            id="fct_a",
            created_at=T0,
            scenario_id=SCENARIO_ID,
            as_of=T0,
            target_id="tgt_a",
            status="estimated",
            mean=-0.02,
            ci_low=-0.05,
            ci_high=0.01,
            ci_level=0.8,
            input_estimate_ids=["est_a"],
            probabilities_used={"out_c1": 0.55},
        ),
        Event(id="evt_a", created_at=T0, kind="heartbeat", occurred_at=T0, payload={"n": 1}),
        MarketEvidence(
            id="mev_tgt_a_c1",
            created_at=T1,
            target_id="tgt_a",
            contract_id="c1",
            venue="VENUE_A",
            event_id="evt_market_move_c1_x",
            as_of=T1,
            lookback_start=T0,
            status="no_detectable_market_evidence",
            move_past_threshold=True,
            residual_significant=True,
            placebo_clear=False,
            move_pts=6.0,
            beta=0.02,
            se=0.01,
            t=2.0,
            p_value=0.045,
            n=120,
            se_method="hac_hc3",
            hac_lags=3,
            n_windows=2,
            window_starts=[T0],
            placebo_p=0.4,
            placebo_n=200,
        ),
        Verification(
            id="ver_a",
            created_at=T1,
            subject_id="est_a",
            subject_version=1,
            subject_kind="estimate",
            target_id="tgt_a",
            outcome_id="out_c1",
            proposed_by="impact_analyst#2",
            as_of=T1,
            change="first",
            gates=[GateResult(gate="point_in_time", kind="code", status="pass")],
            outcome="accepted",
        ),
        ClaimFlag(id="flg_a", created_at=T1, claim_id="clm_a", reason="misread quote"),
    ]


def make_estimate(version: int = 1, created_at: datetime = T0, **kw: object) -> ImpactEstimate:
    base: dict[str, object] = dict(
        id="est_a",
        version=version,
        created_at=created_at,
        outcome_id="out_c1",
        target_id="tgt_a",
        status="estimated",
        mean=0.01 * version,
        sd=0.02,
        horizon=timedelta(days=1),
        claim_ids=["clm_a"],
        price_refs=[PriceRef(ticker="AAA", start=T0, end=T1)],
        method="analyst",
        created_by="impact_analyst#2",
    )
    return ImpactEstimate.model_validate(base | kw)


def sample_tool_call(**kw: object) -> ToolCallRecord:
    base: dict[str, object] = dict(
        run_id="run_1",
        role="stance_researcher",
        agent_id="stance_researcher#1",
        tool="news_feed_query",
        args={"query": "t1", "limit": 5},
        result_summary="3 documents",
        as_of=T0,
        latency_ms=12.5,
        ok=True,
        error=None,
        created_at=T0,
    )
    return ToolCallRecord.model_validate(base | kw)


def sample_llm_call(**kw: object) -> LLMCallRecord:
    base: dict[str, object] = dict(
        run_id="run_1",
        role="planner",
        agent_id="planner#1",
        backend="fake",
        model="fake-model",
        tokens_in=1200,
        tokens_out=300,
        latency_ms=850.0,
        ok=True,
        error=None,
        created_at=T0,
    )
    return LLMCallRecord.model_validate(base | kw)


def sample_run(**kw: object) -> RunRecord:
    base: dict[str, object] = dict(
        run_id="run_1",
        scenario_id=SCENARIO_ID,
        dataset_manifest={"dataset_id": "mini", "schema_version": "1.0", "seed": 7},
        git_commit="0123456789abcdef0123456789abcdef01234567",
        config_hash="a" * 64,
        created_at=T0,
    )
    return RunRecord.model_validate(base | kw)


def sample_route(**kw: object) -> RouteRecord:
    base: dict[str, object] = dict(
        run_id="run_1",
        event_id="evt_market_move_c1_20261001T120000Z",
        kind="market_move",
        status="handled",
        tags=["aggregator:tgt_a"],
        context={"probabilities": {"c1": 0.55}},
        created_at=T0,
    )
    return RouteRecord.model_validate(base | kw)


def sample_directive(**kw: object) -> DirectiveRecord:
    base: dict[str, object] = dict(
        run_id="run_1",
        event_id="evt_new_source_d1",
        round=1,
        index=0,
        kind="spawn",
        status="executed",
        instance_id="stance_researcher#1",
        directive={"kind": "spawn", "role": "stance_researcher", "reason": "new document"},
        source="rule",
        created_at=T0,
    )
    return DirectiveRecord.model_validate(base | kw)


def sample_escalation(**kw: object) -> EscalationRecord:
    base: dict[str, object] = dict(
        id="esc_evt_new_source_d1_1",
        run_id="run_1",
        event_id="evt_new_source_d1",
        reason="conflicting high-confidence claims",
        links=["clm_1", "clm_2"],
        created_at=T0,
    )
    return EscalationRecord.model_validate(base | kw)


def sample_changelog(**kw: object) -> ChangelogRecord:
    base: dict[str, object] = dict(
        id="chg_evt_market_move_c1_x",
        run_id="run_1",
        scenario_id=SCENARIO_ID,
        event_id="evt_market_move_c1_x",
        trigger={"kind": "market_move", "summary": "c1 moved 6 pts"},
        changes=[
            TargetChange(
                target_id="tgt_a",
                forecast_id="fct_tgt_a",
                from_version=1,
                to_version=2,
                kind="material",
                reasons=["mean moved 0.80 sd (threshold 0.5)"],
                old={"status": "estimated", "mean": 0.01},
                new={"status": "estimated", "mean": 0.02},
            )
        ],
        material=True,
        what_changed="tgt_a: mean 0.0100 -> 0.0200",
        why="p(c1) moved; the estimates did not change.",
        written_by="code",
        links={"events": ["evt_market_move_c1_x"]},
        created_at=T0,
    )
    return ChangelogRecord.model_validate(base | kw)
