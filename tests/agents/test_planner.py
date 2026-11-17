"""The planner role: its plan is validated by submit_plan and applied by code."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from agents_samples import done, mini_scenario, reply
from tools_samples import AS_OF, FIXTURE, make_context

from harness.agents.planner import apply_plan, run_planner
from harness.agents.setup import SetupResult, set_up
from harness.core.models import ActorProfile, ImpactTarget, Outcome
from harness.data.filestore import FileStoreAdapter
from harness.llm.client import FakeLLM
from harness.store import RunStore
from harness.tools import default_registry
from harness.tools.planning import PlanIn

DATA = FileStoreAdapter(FIXTURE)


def prepared(tmp_path: Path, store: RunStore, **kw: Any) -> tuple[Any, SetupResult]:
    cfg = mini_scenario(tmp_path, **kw)
    return cfg, set_up(cfg, data=DATA, store=store.objects, as_of=AS_OF)


PLAN = {
    "actors": [
        {"entity_id": "ACT_SENATE_R", "why": "one side"},
        {"entity_id": "ACT_SENATE_D", "why": "other side"},
    ],
    "tasks": [
        {"actor_id": "ACT_SENATE_R", "question": "What does R plan on permits?"},
        {"actor_id": "ACT_SENATE_R", "question": "Anything on drilling?"},
        {"actor_id": "ACT_SENATE_D", "question": "What does D plan on permits?"},
    ],
    "joint_outcomes": [{"components": {"HOUSE_D": True, "SENATE_D": True}, "why": "both"}],
}


def plan_in(**kw: Any) -> PlanIn:
    return PlanIn.model_validate(PLAN | kw)


# ------------------------------------------------------------------ apply_plan (code only)


def test_apply_plan_creates_actor_profiles_and_tasks(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store)
    out = apply_plan(plan_in(), cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    assert [a.id for a in out.actor_profiles] == ["act_ACT_SENATE_R", "act_ACT_SENATE_D"]
    r = run_store.objects.get("act_ACT_SENATE_R")
    assert isinstance(r, ActorProfile) and r.version == 1 and r.stances == []
    assert r.name == "Sen. Grant Halverstrom" and r.kind == "actor"
    assert out.tasks_by_actor["act_ACT_SENATE_R"] == [
        "What does R plan on permits?",
        "Anything on drilling?",
    ]
    assert out.targets == s.targets and out.discovery is None


def test_joint_outcomes_are_listed_not_stored(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store)
    out = apply_plan(plan_in(), cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    assert out.joint_outcomes[0]["components"] == {"HOUSE_D": True, "SENATE_D": True}
    assert out.joint_outcomes[0]["status"] == "deferred to phase 4"
    assert len(run_store.objects.query(Outcome)) == 6  # only the marginal outcomes from setup


def test_no_plan_falls_back_with_a_note(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store)
    out = apply_plan(None, cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    assert out.plan is None and out.actor_profiles == [] and out.targets == s.targets
    assert any("no plan" in n for n in out.notes)


# ------------------------------------------------------------------ discovery


PROPOSED = [
    {"ticker": "SYN_ENRG", "mechanism": "drilling permits", "score": 0.9},
    {"ticker": "SYN_XXUT", "mechanism": "rate decisions", "score": 0.5},  # at the cut-off: kept
    {"ticker": "SYN_NUL1", "mechanism": "vague link", "score": 0.2},
    {"ticker": "SYN_GONE", "mechanism": "not in the data", "score": 0.8},
]


def test_discovery_keeps_scored_targets_and_drops_the_rest_with_reasons(
    tmp_path: Path, run_store: RunStore
) -> None:
    cfg, s = prepared(tmp_path, run_store, targets=[])
    out = apply_plan(
        plan_in(proposed_targets=PROPOSED), cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF
    )
    assert [t.ticker for t in out.targets] == ["SYN_ENRG", "SYN_XXUT"]
    d = out.discovery
    assert d is not None
    assert (d.proposed, d.accepted, d.auto_accepted) == (4, 2, True)
    assert dict(d.dropped) == {
        "SYN_NUL1": "score 0.2 below min_target_score 0.5",
        "SYN_GONE": "no price data at as_of",
    }
    enrg = run_store.objects.get("tgt_SYN_ENRG")
    assert isinstance(enrg, ImpactTarget)
    assert enrg.metadata["discovery"] == {
        "status": "pending",
        "score": 0.9,
        "mechanism": "drilling permits",
        "accepted_by": "auto",
    }
    nul = run_store.objects.get("tgt_SYN_NUL1")
    assert isinstance(nul, ImpactTarget)
    assert nul.metadata["discovery"]["status"] == "dropped"
    assert nul.metadata["discovery"]["reason"] == "score 0.2 below min_target_score 0.5"
    assert len(run_store.objects.query(ImpactTarget)) == 4  # every proposal is on record


def test_discovery_cut_off_comes_from_settings(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(
        tmp_path, run_store, targets=[], research="research: {min_target_score: 0.95}\n"
    )
    out = apply_plan(
        plan_in(proposed_targets=PROPOSED[:2]),
        cfg,
        s,
        data=DATA,
        store=run_store.objects,
        as_of=AS_OF,
    )
    assert out.targets == [] and out.discovery is not None and out.discovery.accepted == 0


def test_discovery_with_no_plan_counts_zero(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store, targets=[])
    out = apply_plan(None, cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    assert out.discovery is not None
    assert (out.discovery.proposed, out.discovery.accepted) == (0, 0)


def test_dropping_is_logged(
    tmp_path: Path, run_store: RunStore, caplog: pytest.LogCaptureFixture
) -> None:
    cfg, s = prepared(tmp_path, run_store, targets=[])
    with caplog.at_level("INFO", logger="harness.agents.planner"):
        apply_plan(
            plan_in(proposed_targets=PROPOSED),
            cfg,
            s,
            data=DATA,
            store=run_store.objects,
            as_of=AS_OF,
        )
    assert "SYN_NUL1" in caplog.text and "dropped" in caplog.text


# ------------------------------------------------------------------ the role, end to end


def test_run_planner_uses_the_submitted_plan(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store)
    llm = FakeLLM([reply(("submit_plan", PLAN)), done("planned")])
    ctx = make_context(run_store, agent_id="planner#1")
    result, out = run_planner(cfg, s, llm=llm, registry=default_registry(), ctx=ctx)
    assert result.status == "done" and result.role == "planner"
    assert [a.id for a in out.actor_profiles] == ["act_ACT_SENATE_R", "act_ACT_SENATE_D"]
    system = llm.calls[0].system
    assert "If X happens" in system and "{{" not in system and "out_SENATE_D_yes" in system


def test_run_planner_retries_after_a_rejected_plan(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store)
    bad = PLAN | {"actors": [{"entity_id": "NOPE", "why": "x"}], "tasks": []}
    llm = FakeLLM([reply(("submit_plan", bad)), reply(("submit_plan", PLAN)), done()])
    ctx = make_context(run_store, agent_id="planner#1")
    _, out = run_planner(cfg, s, llm=llm, registry=default_registry(), ctx=ctx)
    assert len(out.actor_profiles) == 2


def test_run_planner_without_a_plan_still_returns(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store)
    llm = FakeLLM([done("nothing to plan")])
    ctx = make_context(run_store, agent_id="planner#1")
    result, out = run_planner(cfg, s, llm=llm, registry=default_registry(), ctx=ctx)
    assert result.status == "done" and out.plan is None


# ------------------------------------------------------------------ re-running (phase 3c)


def test_apply_plan_can_run_again_and_keeps_existing_profiles(
    tmp_path: Path, run_store: RunStore
) -> None:
    """A user edit re-runs the planner: existing profiles stay as they are, new ones are added."""
    cfg, s = prepared(tmp_path, run_store)
    first = apply_plan(plan_in(), cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    assert first.new_actor_ids == ["act_ACT_SENATE_R", "act_ACT_SENATE_D"]
    r = run_store.objects.get("act_ACT_SENATE_R")
    assert isinstance(r, ActorProfile)
    edited = r.next_version(created_at=AS_OF, name="kept by the researcher")
    run_store.objects.put(edited)
    later = plan_in(
        actors=[*PLAN["actors"], {"entity_id": "ACT_HOUSE_D", "why": "new"}],  # type: ignore[misc]
    )
    again = apply_plan(later, cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    assert again.new_actor_ids == ["act_ACT_HOUSE_D"]
    assert [a.id for a in again.actor_profiles] == [
        "act_ACT_SENATE_R",
        "act_ACT_SENATE_D",
        "act_ACT_HOUSE_D",
    ]
    assert again.actor_profiles[0] == edited  # the stored version, not a fresh v1
    assert len(run_store.objects.history("act_ACT_SENATE_R")) == 2


def test_discovery_can_run_again_without_rewriting_targets(
    tmp_path: Path, run_store: RunStore
) -> None:
    cfg, s = prepared(tmp_path, run_store, targets=[])
    plan = plan_in(proposed_targets=PROPOSED)
    apply_plan(plan, cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    again = apply_plan(plan, cfg, s, data=DATA, store=run_store.objects, as_of=AS_OF)
    assert [t.ticker for t in again.targets] == ["SYN_ENRG", "SYN_XXUT"]
    assert all(len(run_store.objects.history(t.id)) == 1 for t in again.targets)


def test_run_planner_passes_orchestrator_notes(tmp_path: Path, run_store: RunStore) -> None:
    cfg, s = prepared(tmp_path, run_store)
    llm = FakeLLM([reply(("submit_plan", PLAN)), done("planned")])
    ctx = make_context(run_store, agent_id="planner#2")
    note = "User edit: also study <the governor>."
    run_planner(cfg, s, llm=llm, registry=default_registry(), ctx=ctx, notes=[note])
    system = llm.calls[0].system
    assert "<orchestrator_notes>" in system and "\\u003cthe governor>" in system
    assert "<the governor>" not in system  # quoted as data, never raw markup
