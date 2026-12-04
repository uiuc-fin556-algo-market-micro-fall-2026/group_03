"""propose_exposure_estimate (phase 7c v2): a sourced claim plus a labelled exposure fact."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from test_estimate_tools import EST_ID, OUT, TGT
from test_estimate_tools import ctx as ctx  # noqa: F401  (the cell, target and claim)

from harness.core.models import ExposureFact, ImpactEstimate
from harness.core.scenario_config import ResearchSettings
from harness.core.timeutils import later_dates
from harness.tools import control, default_registry
from harness.tools.context import ToolContext
from harness.tools.permissions import EXPOSURE_ROLES, EXPOSURE_TOOL, ROLE_PERMISSIONS
from harness.tools.registry import Registry, ToolResult

ON = ResearchSettings(exposure_reasoning=True)


@pytest.fixture
def reg() -> Registry:
    return Registry(control.TOOLS, {"a": frozenset(t.name for t in control.TOOLS)})


def call(reg: Registry, ctx: ToolContext, *, on: bool = True, **kw: Any) -> ToolResult:
    args: dict[str, Any] = {
        "outcome_id": OUT,
        "target_id": TGT,
        "mean": -0.03,
        "sd": 0.05,
        "horizon_days": 1.0,
        "claim_ids": ["clm_a"],
        "method": "mechanism plus exposure",
        "rationale": "the sourced rule cuts output; most of the target's revenue comes from it",
        "exposure_basis": [
            {"kind": "model_background", "text": "Most of its revenue comes from that activity."}
        ],
    } | kw
    return reg.call(
        "a", "propose_exposure_estimate", args, replace(ctx, research=ON) if on else ctx
    )


def test_stores_the_estimate_with_its_labelled_facts(reg: Registry, ctx: ToolContext) -> None:
    res = call(
        reg,
        ctx,
        exposure_basis=[
            {"kind": "model_background", "text": "Most of its revenue comes from that activity."},
            {
                "kind": "entity_record",
                "text": "Its record lists that sector.",
                "entity_id": "CO_SYN_ENRG",
            },
        ],
    )
    assert res.ok, res.error
    [est] = ctx.store.objects.query(ImpactEstimate)
    assert est.id == EST_ID and est.status == "estimated" and est.claim_ids == ["clm_a"]
    assert [f.kind for f in est.exposure_basis] == ["model_background", "entity_record"]
    assert res.result is not None and len(res.result["exposure_basis"]) == 2


def test_refused_when_the_scenario_does_not_allow_it(reg: Registry, ctx: ToolContext) -> None:
    res = call(reg, ctx, on=False)
    assert not res.ok and "not enabled" in (res.error.message if res.error else "")


def test_needs_a_sourced_claim(reg: Registry, ctx: ToolContext) -> None:
    res = call(reg, ctx, claim_ids=[])
    assert not res.ok and "claim" in (res.error.message if res.error else "")


@pytest.mark.parametrize(("mean", "sd"), [(-0.03, 0.039), (-0.08, 0.07)])
def test_the_interval_must_be_wider(
    reg: Registry, ctx: ToolContext, mean: float, sd: float
) -> None:
    # floor: max(2 x min_prior_sd 0.02, |mean|)
    res = call(reg, ctx, mean=mean, sd=sd)
    assert not res.ok and "too narrow" in (res.error.message if res.error else "")


def test_a_fact_naming_a_later_time_is_refused(reg: Registry, ctx: ToolContext) -> None:
    fact = {"kind": "model_background", "text": "After the vote in December 2026 it fell."}
    res = call(reg, ctx, exposure_basis=[fact])
    assert not res.ok and "later time" in (res.error.message if res.error else "")


def test_an_entity_record_must_exist(reg: Registry, ctx: ToolContext) -> None:
    bad = {"kind": "entity_record", "text": "Its record says so.", "entity_id": "CO_NOPE"}
    res = call(reg, ctx, exposure_basis=[bad])
    assert not res.ok and "no entity record" in (res.error.message if res.error else "")
    stray = {"kind": "model_background", "text": "General fact.", "entity_id": "CO_SYN_ENRG"}
    assert not call(reg, ctx, exposure_basis=[stray]).ok


def test_a_plain_estimate_replaces_the_facts(reg: Registry, ctx: ToolContext) -> None:
    assert call(reg, ctx).ok
    res = reg.call(
        "a",
        "propose_estimate",
        {
            "outcome_id": OUT,
            "target_id": TGT,
            "status": "estimated",
            "mean": -0.03,
            "sd": 0.05,
            "horizon_days": 1.0,
            "claim_ids": ["clm_a"],
            "method": "sourced",
        },
        ctx,
    )
    assert res.ok and res.result is not None and "exposure_basis" not in res.result
    est = ctx.store.objects.get(EST_ID)
    assert isinstance(est, ImpactEstimate) and est.version == 2 and est.exposure_basis == []


# ------------------------------------------------------------------ off = as before


def test_without_facts_an_estimate_serializes_as_before() -> None:
    at = datetime(2026, 11, 1, tzinfo=UTC)
    base = dict(
        id="est_x",
        created_at=at,
        outcome_id="o",
        target_id="t",
        horizon=timedelta(days=1),
        method="m",
    )
    plain = ImpactEstimate(**base, status="no_detectable_effect")
    assert "exposure_basis" not in json.loads(plain.model_dump_json())
    with_fact = ImpactEstimate(
        **base,
        status="estimated",
        mean=0.01,
        sd=0.05,
        claim_ids=["c"],
        exposure_basis=[ExposureFact(kind="model_background", text="x")],
    )
    assert ImpactEstimate.model_validate_json(with_fact.model_dump_json()) == with_fact
    with pytest.raises(ValueError, match="exposure basis"):
        ImpactEstimate(
            **base,
            status="estimated",
            mean=0.01,
            sd=0.05,
            exposure_basis=[ExposureFact(kind="model_background", text="x")],
        )


def test_the_tool_is_granted_only_with_the_setting() -> None:
    off, on = default_registry(), default_registry(exposure_reasoning=True)
    for role, tools in ROLE_PERMISSIONS.items():
        assert {s.name for s in off.list_tools(role)} == tools
        extra = {EXPOSURE_TOOL} if role in EXPOSURE_ROLES else set()
        assert {s.name for s in on.list_tools(role)} == tools | extra


def test_later_dates() -> None:
    at = datetime(2026, 10, 20, tzinfo=UTC)
    text = "Since 2019; in 2025-06; on Oct 19, 2026; then 2026-10-21, November 2026 and 2027."
    assert later_dates(text, at) == ["2026-10-21", "November 2026", "2027"]
    assert later_dates("No dates here.", at) == []


# ------------------------------------------------------------------ the veto (7c v2)

from harness.core.models import MarketEvidence  # noqa: E402
from harness.store.logs import ToolCallRecord  # noqa: E402


def study(ctx: ToolContext, p: float, *, agent: str | None = None, ok: bool = True) -> None:
    from harness.core.models import ImpactTarget

    tgt = ctx.store.objects.get(TGT)
    if isinstance(tgt, ImpactTarget) and tgt.ticker is None:  # setup sets it in a replay
        ctx.store.objects.put(tgt.next_version(created_at=tgt.created_at, ticker="SYN_ENRG"))
    ctx.store.logs.log_tool_call(
        ToolCallRecord(
            run_id=ctx.run_id,
            role="impact_analyst",
            agent_id=agent or ctx.agent_id,
            tool="event_study",
            args={"ticker": "SYN_ENRG"},
            result_summary="event study",
            result={"ticker": "SYN_ENRG", "car": 0.001, "se": 0.004, "p_value": p} if ok else None,
            ok=ok,
            error=None if ok else "insufficient_data: too few bars",
            latency_ms=1.0,
            as_of=ctx.as_of,
            created_at=ctx.clock.now() - timedelta(minutes=1),
        )
    )


def opening(ctx: ToolContext, **kw: Any) -> None:
    base: dict[str, Any] = dict(
        id=f"mev_{TGT}_C",
        created_at=ctx.as_of - timedelta(days=5),
        target_id=TGT,
        contract_id="C",
        venue="VENUE_A",
        as_of=ctx.as_of - timedelta(days=5),
        lookback_start=ctx.as_of - timedelta(days=60),
        status="no_detectable_market_evidence",
        move_past_threshold=False,
        move_condition_waived=True,
        residual_significant=False,
        placebo_clear=False,
        move_pts=0.0,
        beta=0.002,
        se=0.005,
        p_value=0.7,
        placebo_p=0.6,
        n=300,
    )
    ctx.store.objects.put(MarketEvidence.model_validate(base | kw))


def refused(res: ToolResult) -> str:
    assert not res.ok and res.error is not None
    return res.error.message


def test_an_event_study_showing_no_reaction_does_not_veto(reg: Registry, ctx: ToolContext) -> None:
    """Check (a) was dropped: a pledge-day non-reaction is not a contradiction."""
    study(ctx, 0.87)
    assert call(reg, ctx).ok


def test_veto_b_opening_interval_excludes_the_implied_gap(reg: Registry, ctx: ToolContext) -> None:
    opening(ctx)  # gap interval 0.002 +- 1.96 x 0.005 = [-0.0078, 0.0118]
    assert "opening market evidence" in refused(call(reg, ctx, mean=-0.03, sd=0.05))
    assert call(reg, ctx, mean=-0.005, sd=0.04).ok  # inside: no contradiction


def test_veto_b_uses_the_other_sides_estimate_for_the_gap(reg: Registry, ctx: ToolContext) -> None:
    from harness.core.models import Outcome

    ctx.store.objects.put(
        Outcome(id="out_C_no", created_at=ctx.as_of, label="C no", components={"C": False})
    )
    ctx.store.objects.put(
        ImpactEstimate(
            id="est_impact_analyst-3_out_C_no_" + TGT,
            created_at=ctx.as_of,
            outcome_id="out_C_no",
            target_id=TGT,
            status="estimated",
            mean=-0.03,
            sd=0.05,
            horizon=timedelta(days=1),
            method="test",
            created_by="impact_analyst#3",
        )
    )
    opening(ctx)
    assert call(reg, ctx, mean=-0.03, sd=0.05).ok  # gap 0: inside the interval


@pytest.mark.parametrize(
    "kw",
    [
        dict(
            status="insufficient_data",
            residual_significant=None,
            placebo_clear=None,
            beta=None,
            se=None,
            p_value=None,
            placebo_p=None,
            n=0,
            note="placebo: too few shifts",
        ),
        dict(move_condition_waived=False),  # not opening-pass evidence
    ],
)
def test_veto_b_needs_opening_evidence_with_enough_data(
    reg: Registry, ctx: ToolContext, kw: dict[str, Any]
) -> None:
    opening(ctx, **kw)
    assert call(reg, ctx, mean=-0.03, sd=0.05).ok


# ------------------------------------------------------------------ 7c v2.2: widen, not refuse

WIDEN = ResearchSettings(exposure_reasoning=True, exposure_widen_sd=True)


@pytest.mark.parametrize(("mean", "sd", "floor"), [(-0.03, 0.039, 0.04), (-0.08, 0.07, 0.08)])
def test_with_widening_a_narrow_sd_is_stored_at_the_floor(
    reg: Registry, ctx: ToolContext, mean: float, sd: float, floor: float
) -> None:
    args: dict[str, Any] = {
        "outcome_id": OUT,
        "target_id": TGT,
        "mean": mean,
        "sd": sd,
        "horizon_days": 1.0,
        "claim_ids": ["clm_a"],
        "method": "mechanism plus exposure",
        "rationale": "the sourced rule cuts output; most of the target's revenue comes from it",
        "exposure_basis": [{"kind": "model_background", "text": "Most revenue is from it."}],
    }
    res = reg.call("a", "propose_exposure_estimate", args, replace(ctx, research=WIDEN))
    assert res.ok, res.error
    [est] = ctx.store.objects.query(ImpactEstimate)
    assert est.sd == pytest.approx(floor) and est.mean == mean
    assert res.result is not None and res.result["sd"] == pytest.approx(floor)
    assert f"sd {sd:g} was below the minimum" in res.result["note"]
    assert f"widened to {floor:g}" in res.result["note"]


def test_with_widening_a_wide_sd_is_unchanged_and_has_no_note(
    reg: Registry, ctx: ToolContext
) -> None:
    res = reg.call(
        "a",
        "propose_exposure_estimate",
        {
            "outcome_id": OUT,
            "target_id": TGT,
            "mean": -0.03,
            "sd": 0.05,
            "horizon_days": 1.0,
            "claim_ids": ["clm_a"],
            "method": "m",
            "rationale": "r",
            "exposure_basis": [{"kind": "model_background", "text": "Most revenue is from it."}],
        },
        replace(ctx, research=WIDEN),
    )
    assert res.ok and res.result is not None
    assert res.result["sd"] == 0.05 and "note" not in res.result


def test_widening_does_not_bypass_the_other_checks(reg: Registry, ctx: ToolContext) -> None:
    res = reg.call(
        "a",
        "propose_exposure_estimate",
        {
            "outcome_id": OUT,
            "target_id": TGT,
            "mean": -0.03,
            "sd": 0.01,
            "horizon_days": 1.0,
            "claim_ids": ["clm_a"],
            "method": "m",
            "rationale": "r",
            "exposure_basis": [
                {"kind": "model_background", "text": "After the vote in December 2026 it fell."}
            ],
        },
        replace(ctx, research=WIDEN),
    )
    assert not res.ok and "later time" in (res.error.message if res.error else "")
    assert ctx.store.objects.query(ImpactEstimate) == []
