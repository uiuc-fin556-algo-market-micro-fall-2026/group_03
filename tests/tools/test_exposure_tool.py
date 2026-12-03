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
