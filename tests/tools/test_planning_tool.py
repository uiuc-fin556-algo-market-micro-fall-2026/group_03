"""submit_plan: the planner's structured output. Validates, stores nothing."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from tools_samples import AS_OF, SCENARIO_ID

from harness.core.models import DriverMarket, Scenario, VersionedModel
from harness.store import RunStore
from harness.tools import planning
from harness.tools.context import ToolContext
from harness.tools.registry import Registry, ToolResult


def setup_scenario(store: RunStore, *, targets: list[str]) -> None:
    store.objects.put(
        Scenario(
            id=SCENARIO_ID,
            created_at=AS_OF,
            question="If X happens, what happens to Y?",
            driver_market_ids=["mkt_HOUSE_D", "mkt_SENATE_D"],
            target_ids=targets,
        )
    )
    for cid in ("HOUSE_D", "SENATE_D"):
        store.objects.put(
            DriverMarket(
                id=f"mkt_{cid}",
                created_at=AS_OF,
                contract_id=cid,
                venue="VENUE_A",
                title=cid,
                outcome_id=f"out_{cid}_yes",
                resolves_at=AS_OF + timedelta(days=10),
            )
        )


@pytest.fixture
def reg() -> Registry:
    return Registry(planning.TOOLS, {"planner": frozenset({"submit_plan"})})


def submit(reg: Registry, ctx: ToolContext, **kw: Any) -> ToolResult:
    plan: dict[str, Any] = {
        "actors": [{"entity_id": "ACT_SENATE_R", "why": "leads one side"}],
        "tasks": [{"actor_id": "ACT_SENATE_R", "question": "What does R plan for permits?"}],
        "joint_outcomes": [
            {"components": {"HOUSE_D": True, "SENATE_D": True}, "why": "both together"}
        ],
    } | kw
    return reg.call("planner", "submit_plan", plan, ctx)


def all_objects(store: RunStore) -> list[VersionedModel]:
    from harness.store.schema import OBJECT_SPECS

    return [o for spec in OBJECT_SPECS for o in store.objects.query(spec.model)]


def test_valid_plan_is_echoed_and_nothing_is_stored(
    reg: Registry, ctx: ToolContext, run_store: RunStore
) -> None:
    setup_scenario(run_store, targets=["tgt_SYN_ENRG"])
    before = all_objects(run_store)
    res = submit(reg, ctx)
    assert res.ok, res.error
    assert res.result is not None and res.result["accepted"] is True
    plan = res.result["plan"]
    assert [a["entity_id"] for a in plan["actors"]] == ["ACT_SENATE_R"]
    assert plan["joint_outcomes"][0]["components"] == {"HOUSE_D": True, "SENATE_D": True}
    assert all_objects(run_store) == before


def test_proposed_targets_allowed_in_a_discovery_run(
    reg: Registry, ctx: ToolContext, run_store: RunStore
) -> None:
    setup_scenario(run_store, targets=[])
    res = submit(
        reg,
        ctx,
        proposed_targets=[
            {"ticker": "SYN_ENRG", "mechanism": "drilling permits", "score": 0.9},
            {"ticker": "SYN_NUL1", "mechanism": "weak link", "score": 0.2},
        ],
    )
    assert res.ok, res.error
    assert res.result is not None and len(res.result["plan"]["proposed_targets"]) == 2


@pytest.mark.parametrize(
    ("kw", "targets", "message"),
    [
        ({"actors": [{"entity_id": "NOPE", "why": "x"}], "tasks": []}, ["t"], "unknown entity"),
        (
            {"actors": [{"entity_id": "ACT_SENATE_R", "why": "a"}] * 2, "tasks": []},
            ["t"],
            "more than once",
        ),
        ({"tasks": [{"actor_id": "ACT_GOV_D", "question": "q"}]}, ["t"], "not in actors"),
        (
            {"joint_outcomes": [{"components": {"HOUSE_D": True, "GOV_XX": True}, "why": "w"}]},
            ["t"],
            "GOV_XX",
        ),
        (
            {"proposed_targets": [{"ticker": "SYN_ENRG", "mechanism": "m", "score": 0.9}]},
            ["tgt_SYN_ENRG"],
            "fixed targets",
        ),
        (
            {"proposed_targets": [{"ticker": "SYN_ENRG", "mechanism": "m", "score": 0.9}] * 2},
            [],
            "more than once",
        ),
    ],
)
def test_bad_plans_are_rejected_with_a_reason(
    reg: Registry,
    ctx: ToolContext,
    run_store: RunStore,
    kw: dict[str, Any],
    targets: list[str],
    message: str,
) -> None:
    setup_scenario(run_store, targets=targets)
    res = submit(reg, ctx, **kw)
    assert res.error is not None and res.error.code == "rejected", res
    assert message in res.error.message


@pytest.mark.parametrize(
    "kw",
    [
        {"joint_outcomes": [{"components": {"HOUSE_D": True}, "why": "one is not joint"}]},
        {"proposed_targets": [{"ticker": "SYN_ENRG", "mechanism": "m", "score": 1.5}]},
        {"proposed_targets": [{"ticker": "SYN_ENRG", "mechanism": " ", "score": 0.5}]},
        {"actors": [{"entity_id": "ACT_SENATE_R"}]},  # why is required
    ],
)
def test_malformed_plans_are_invalid_args(
    reg: Registry, ctx: ToolContext, run_store: RunStore, kw: dict[str, Any]
) -> None:
    setup_scenario(run_store, targets=[])
    res = submit(reg, ctx, **kw)
    assert res.error is not None and res.error.code == "invalid_args"


def test_plan_without_a_set_up_scenario_is_rejected(reg: Registry, ctx: ToolContext) -> None:
    res = submit(reg, ctx)
    assert res.error is not None and res.error.code == "rejected"
    assert "not set up" in res.error.message
