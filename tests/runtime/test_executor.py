"""Directive executor (phase-3.md §3c): validate every directive, act, log every one.

Within one round, state changes (fire, extend, redirect, broadcast, grant/revoke, escalate, noop)
apply immediately in order; role runs (spawn, rerun) start after them, in parallel, and are logged
in directive order. Most tests use a fake launcher; the last ones run real roles with FakeLLM.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from runtime_samples import T0, FakeLauncher, H, beat, doc, hour, world

from harness.core.models import Budget, Event, ImpactEstimate
from harness.runtime.directives import (
    NEVER_GRANTABLE,
    Broadcast,
    DirectiveExecutor,
    Escalate,
    Extend,
    Fire,
    GrantTool,
    InvalidDirective,
    Noop,
    Redirect,
    Rerun,
    RevokeTool,
    Spawn,
)
from harness.store import RunStore
from harness.tools import default_registry

RUN = "run_1"
BUDGET = Budget(per_event=10_000, per_day=50_000)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "s.sqlite", scenario_id="scn_test")
    world(s)
    try:
        yield s
    finally:
        s.close()


def executor(store: RunStore, launcher: FakeLauncher | None = None, **kw: Any) -> DirectiveExecutor:
    return DirectiveExecutor(
        store,
        run_id=RUN,
        launcher=launcher or FakeLauncher(),
        registry=default_registry(),
        budget=kw.pop("budget", BUDGET),
        **kw,
    )


EVENT = doc("doc_1", 10, ["alice"])


def run(ex: DirectiveExecutor, items: Sequence[Any], event: Event = EVENT, rnd: int = 1) -> list:  # type: ignore[type-arg]
    return ex.execute(items, event=event, round=rnd, source="rule")


def R(**kw: Any) -> dict[str, Any]:
    return {"reason": "test", **kw}


SPAWN_ALICE = Spawn(role="stance_researcher", actor_id="act_alice", **R())
SPAWN_CELL = Spawn(role="impact_analyst", outcome_id="out_C_yes", target_ids=["tgt_a"], **R())


def errors_of(out: list) -> list[str]:  # type: ignore[type-arg]
    return [e for o in out for e in o.errors]


# ------------------------------------------------------------------ spawn


def test_spawn_runs_the_role_at_event_time_and_logs_it(store: RunStore) -> None:
    fl = FakeLauncher(written=["clm_9"])
    ex = executor(store, fl)
    [out] = run(ex, [SPAWN_ALICE])
    assert out.status == "executed" and out.instance_id == "stance_researcher#1"
    [(inst, notes, as_of)] = fl.calls
    assert as_of == EVENT.created_at and notes == []  # no notes, no earlier run
    researcher_tools = {t.name for t in default_registry().list_tools("stance_researcher")}
    assert inst.tools == researcher_tools and inst.token_cap == BUDGET.per_event
    [rec] = store.logs.directives(run_id=RUN)
    assert rec.kind == "spawn" and rec.status == "executed" and rec.source == "rule"
    assert rec.event_id == EVENT.id and rec.round == 1 and rec.index == 0
    assert rec.result["run"]["written"] == ["clm_9"]
    live = ex.registry.get("stance_researcher#1")
    assert live is not None and live.runs == 1 and live.written == ("clm_9",)


def test_spawn_notes_are_passed_to_the_run(store: RunStore) -> None:
    fl = FakeLauncher()
    run(
        executor(store, fl),
        [Spawn(role="stance_researcher", actor_id="act_alice", notes="doc_1 is new", **R())],
    )
    assert fl.calls[0][1] == ["doc_1 is new"]


@pytest.mark.parametrize(
    ("directive", "match"),
    [
        (Spawn(role="stance_researcher", actor_id="act_nobody", **R()), "act_nobody"),
        (
            Spawn(role="impact_analyst", outcome_id="out_none", target_ids=["tgt_a"], **R()),
            "out_none",
        ),
        (
            Spawn(role="impact_analyst", outcome_id="out_C_yes", target_ids=["tgt_zz"], **R()),
            "tgt_zz",
        ),
    ],
)
def test_spawn_scope_must_exist_at_event_time(
    store: RunStore, directive: Spawn, match: str
) -> None:
    out = run(executor(store), [directive])
    assert out[0].status == "rejected" and match in errors_of(out)[0]


def test_spawn_scope_not_yet_visible_is_rejected(store: RunStore) -> None:
    from harness.core.models import ActorProfile

    store.objects.put(ActorProfile(id="act_late", created_at=hour(20), name="Late", kind="person"))
    out = run(executor(store), [Spawn(role="stance_researcher", actor_id="act_late", **R())])
    assert out[0].status == "rejected"  # the event is at 10h; the profile appears at 20h


def test_a_covered_scope_needs_a_rerun_not_a_second_spawn(store: RunStore) -> None:
    ex = executor(store)
    run(ex, [SPAWN_ALICE, SPAWN_CELL, Spawn(role="planner", **R())])
    again = run(
        ex,
        [
            SPAWN_ALICE,
            Spawn(
                role="impact_analyst", outcome_id="out_C_yes", target_ids=["tgt_b", "tgt_a"], **R()
            ),
            Spawn(role="planner", **R()),
        ],
        rnd=2,
    )
    assert [o.status for o in again] == ["rejected"] * 3
    assert all("rerun" in e for e in errors_of(again))


def test_two_spawns_of_one_scope_in_a_round(store: RunStore) -> None:
    out = run(executor(store), [SPAWN_ALICE, SPAWN_ALICE])
    assert [o.status for o in out] == ["executed", "rejected"]
    assert "this round" in errors_of(out)[0]


# ------------------------------------------------------------------ grant / revoke


@pytest.mark.parametrize("tool", sorted(NEVER_GRANTABLE))
def test_never_grantable_tools_are_rejected_with_a_reason(store: RunStore, tool: str) -> None:
    ex = executor(store)
    run(ex, [SPAWN_ALICE])
    [out] = run(ex, [GrantTool(instance_id="stance_researcher#1", tool=tool, **R())], rnd=2)
    assert out.status == "rejected"
    assert out.errors == (f"{tool} is never grantable (a role-exclusive output)",)
    inst = ex.registry.get("stance_researcher#1")
    assert inst is not None and tool not in inst.tools
    [rec] = store.logs.directives(status="rejected")
    assert rec.errors == list(out.errors) and rec.directive["tool"] == tool


def test_grant_and_revoke_rules(store: RunStore) -> None:
    ex = executor(store)
    run(ex, [SPAWN_ALICE])
    iid = "stance_researcher#1"
    out = run(
        ex,
        [
            GrantTool(instance_id=iid, tool="get_market_snapshot", **R()),  # ok
            GrantTool(instance_id=iid, tool="get_market_snapshot", **R()),  # already held
            GrantTool(instance_id=iid, tool="no_such_tool", **R()),  # not in the registry
            GrantTool(instance_id="ghost#1", tool="web_search", **R()),  # unknown instance
            RevokeTool(instance_id=iid, tool="write_claim", **R()),  # ok
            RevokeTool(instance_id=iid, tool="write_claim", **R()),  # no longer held
            RevokeTool(instance_id=iid, tool="declare_done", **R()),  # revoke is always allowed
        ],
        rnd=2,
    )
    assert [o.status for o in out] == [
        "executed",
        "rejected",
        "rejected",
        "rejected",
        "executed",
        "rejected",
        "executed",
    ]
    errs = errors_of(out)
    assert "already holds" in errs[0] and "no_such_tool" in errs[1] and "ghost#1" in errs[2]
    assert "does not hold" in errs[3]
    inst = ex.registry.get(iid)
    assert inst is not None
    assert "get_market_snapshot" in inst.tools and "write_claim" not in inst.tools
    assert "declare_done" not in inst.tools


# ------------------------------------------------------------------ fire, extend, redirect


def test_fire_extend_and_their_limits(store: RunStore) -> None:
    ex = executor(store)
    run(ex, [SPAWN_ALICE, SPAWN_CELL])
    out = run(
        ex,
        [
            Extend(instance_id="impact_analyst#1", tokens=5_000, **R()),  # 15k <= 50k
            Extend(instance_id="impact_analyst#1", tokens=40_000, **R()),  # 55k > per_day
            Fire(instance_id="stance_researcher#1", **R()),
            Fire(instance_id="stance_researcher#1", **R()),  # already fired
            Redirect(instance_id="stance_researcher#1", instructions="x", **R()),  # fired
            Extend(instance_id="ghost#3", tokens=1, **R()),
        ],
        rnd=2,
    )
    assert [o.status for o in out] == [
        "executed",
        "rejected",
        "executed",
        "rejected",
        "rejected",
        "rejected",
    ]
    errs = errors_of(out)
    assert (
        "per_day" in errs[0] and "fired" in errs[1] and "fired" in errs[2] and "ghost#3" in errs[3]
    )
    a = ex.registry.get("impact_analyst#1")
    assert a is not None and a.token_cap == 15_000
    # a fired actor can be researched again by a fresh instance
    [again] = run(ex, [SPAWN_ALICE], rnd=3)
    assert again.status == "executed" and again.instance_id == "stance_researcher#2"


def test_direction_broadcasts_and_the_trail_reach_the_next_run(store: RunStore) -> None:
    fl = FakeLauncher(written=["clm_1"])
    ex = executor(store, fl)
    run(ex, [SPAWN_ALICE])
    run(
        ex,
        [
            Redirect(instance_id="stance_researcher#1", instructions="focus on permits", **R()),
            Broadcast(message="debate tonight", **R()),
            Rerun(instance_id="stance_researcher#1", notes="doc_2 arrived", **R()),
        ],
        rnd=2,
    )
    notes = fl.calls[-1][1]
    assert notes[0] == "Direction: focus on permits"
    assert notes[1] == "Broadcast: debate tonight"
    assert notes[2] == "doc_2 arrived"
    assert notes[3].startswith("Your previous run ended 'done': ran stance_researcher#1")
    assert "clm_1" in notes[3]
    run(ex, [Rerun(instance_id="stance_researcher#1", **R())], rnd=3)
    assert not any(n.startswith("Broadcast") for n in fl.calls[-1][1])  # delivered once


# ------------------------------------------------------------------ rerun


def _estimate_by(store: RunStore, agent: str | None, est_id: str = "est_9") -> None:
    store.objects.put(
        ImpactEstimate(
            id=est_id,
            created_at=T0 + H,
            outcome_id="out_C_yes",
            target_id="tgt_a",
            status="estimated",
            mean=0.01,
            sd=0.01,
            horizon=timedelta(days=1),
            method="test",
            created_by=agent,
        )
    )


def test_rerun_of_an_estimate_runs_the_instance_that_wrote_it(store: RunStore) -> None:
    fl = FakeLauncher()
    ex = executor(store, fl)
    run(ex, [SPAWN_CELL])
    _estimate_by(store, "impact_analyst#1")
    [out] = run(ex, [Rerun(estimate_id="est_9", **R())], event=beat(12), rnd=1)
    assert out.status == "executed" and out.instance_id == "impact_analyst#1"
    assert any("est_9" in n for n in fl.calls[-1][1])
    assert fl.calls[-1][2] == hour(12)


@pytest.mark.parametrize(
    ("agent", "est", "match"),
    [
        (None, "est_9", "no live instance"),  # written by the runtime
        ("impact_analyst#7", "est_9", "no live instance"),  # an instance this run never had
        ("impact_analyst#1", "est_missing", "est_missing"),
    ],
)
def test_rerun_rejections(store: RunStore, agent: str | None, est: str, match: str) -> None:
    ex = executor(store)
    run(ex, [SPAWN_CELL])
    _estimate_by(store, agent)
    [out] = run(ex, [Rerun(estimate_id=est, **R())], rnd=2)
    assert out.status == "rejected" and match in out.errors[0]


def test_state_changes_apply_before_runs_within_a_round(store: RunStore) -> None:
    fl = FakeLauncher()
    ex = executor(store, fl)
    run(ex, [SPAWN_ALICE])
    out = run(
        ex,
        [
            Rerun(instance_id="stance_researcher#1", **R()),
            GrantTool(instance_id="stance_researcher#1", tool="get_market_snapshot", **R()),
            Spawn(role="planner", **R()),
            GrantTool(instance_id="planner#1", tool="fetch_page", **R()),  # not spawned yet
            Rerun(instance_id="stance_researcher#1", **R()),  # already scheduled
        ],
        rnd=2,
    )
    assert [o.status for o in out] == ["executed", "executed", "executed", "rejected", "rejected"]
    assert "planner#1" in out[3].errors[0] and "this round" in out[4].errors[0]
    rerun_inst = fl.calls[1][0]
    assert "get_market_snapshot" in rerun_inst.tools  # the grant applied before the run
    recs = store.logs.directives(run_id=RUN, event_id=EVENT.id)
    assert [(r.round, r.kind) for r in recs if r.status == "executed"][-3:] == [
        (2, "grant_tool"),
        (2, "rerun"),
        (2, "spawn"),
    ]  # runs are logged after the round's state changes, in directive order


def test_a_rerun_of_an_instance_fired_later_in_the_round_does_not_run(store: RunStore) -> None:
    fl = FakeLauncher()
    ex = executor(store, fl)
    run(ex, [SPAWN_ALICE])
    out = run(
        ex,
        [
            Rerun(instance_id="stance_researcher#1", **R()),
            Fire(instance_id="stance_researcher#1", **R()),
        ],
        rnd=2,
    )
    assert [o.status for o in out] == ["rejected", "executed"]
    assert "fired" in out[0].errors[0] and len(fl.calls) == 1


# ------------------------------------------------------------------ escalate, noop, invalid


def test_escalate_writes_to_the_queue(store: RunStore) -> None:
    ex = executor(store)
    out = run(
        ex,
        [
            Escalate(links=["clm_1"], **R(reason="conflicting claims")),
            Escalate(**R(reason="big change")),
        ],
    )
    assert [o.result["escalation_id"] for o in out] == [
        f"esc_{EVENT.id}_1",
        f"esc_{EVENT.id}_2",
    ]
    a, b = store.logs.escalations(run_id=RUN)
    assert a.reason == "conflicting claims" and a.links == ["clm_1"] and a.status == "open"
    assert a.created_at == EVENT.created_at and b.reason == "big change"


def test_noop_and_invalid_items_are_logged(store: RunStore) -> None:
    ex = executor(store)
    bad = InvalidDirective(
        raw={"kind": "explode", "reason": "x"}, errors=["unknown kind 'explode'"]
    )
    worse = InvalidDirective(raw="not an object", errors=["not an object"])
    out = run(ex, [Noop(**R()), bad, worse])
    assert [o.status for o in out] == ["executed", "rejected", "rejected"]
    recs = store.logs.directives(run_id=RUN)
    assert [(r.kind, r.status) for r in recs] == [
        ("noop", "executed"),
        ("explode", "rejected"),
        ("invalid", "rejected"),
    ]
    assert recs[2].directive == {"raw": "not an object"}


def test_every_directive_is_logged(store: RunStore) -> None:
    ex = executor(store)
    items = [SPAWN_ALICE, SPAWN_ALICE, Noop(**R()), Fire(instance_id="nobody#1", **R())]
    run(ex, items)
    assert len(store.logs.directives(run_id=RUN)) == len(items)


# ------------------------------------------------------------------ runs, resume, setup


def test_a_crashing_role_is_an_executed_directive_with_an_error_run(store: RunStore) -> None:
    [out] = run(executor(store, FakeLauncher(fail=True)), [SPAWN_ALICE])
    assert out.status == "executed"
    assert out.result["run"]["status"] == "error"
    assert "role crashed" in out.result["run"]["error"]


def test_runs_in_a_round_go_in_parallel_and_come_back_in_order(store: RunStore) -> None:
    fl = FakeLauncher(delay=0.05)
    ex = executor(store, fl, max_concurrency=3)
    out = run(ex, [SPAWN_ALICE, SPAWN_CELL, Spawn(role="planner", **R())])
    assert fl.max_active >= 2
    assert [o.instance_id for o in out] == ["stance_researcher#1", "impact_analyst#1", "planner#1"]
    assert [r.instance_id for r in store.logs.directives(run_id=RUN)] == [
        "stance_researcher#1",
        "impact_analyst#1",
        "planner#1",
    ]


def test_an_executor_rebuilt_from_the_store_continues(store: RunStore) -> None:
    ex = executor(store)
    run(ex, [SPAWN_ALICE, SPAWN_CELL])
    run(ex, [GrantTool(instance_id="impact_analyst#1", tool="web_search", **R())], rnd=2)
    again = executor(store)
    assert again.registry.instances() == ex.registry.instances()
    [out] = run(
        again,
        [Spawn(role="impact_analyst", outcome_id="out_D_yes", target_ids=["tgt_b"], **R())],
        rnd=3,
    )
    assert out.instance_id == "impact_analyst#2"


def test_setup_instances_are_adopted_without_running(store: RunStore) -> None:
    fl = FakeLauncher()
    ex = executor(store, fl)
    ex.adopt(
        "impact_analyst#3",
        Spawn(
            role="impact_analyst", outcome_id="out_C_yes", target_ids=["tgt_a"], reason="setup pass"
        ),
        run={"status": "done", "summary": "static pass", "written": ["est_1"]},
        at=T0,
    )
    assert fl.calls == []
    [rec] = store.logs.directives(run_id=RUN)
    assert rec.source == "setup" and rec.event_id == "evt_setup" and rec.kind == "spawn"
    inst = ex.registry.get("impact_analyst#3")
    assert inst is not None and inst.runs == 1 and inst.written == ("est_1",)
    [out] = run(
        ex, [Spawn(role="impact_analyst", outcome_id="out_D_yes", target_ids=["tgt_b"], **R())]
    )
    assert out.instance_id == "impact_analyst#4"


# ------------------------------------------------------------------ real roles with FakeLLM


def test_real_roles_run_with_granted_tools_at_event_time(tmp_path: Path) -> None:
    from harness.agents.setup import set_up
    from harness.core.budget import BudgetMeter
    from harness.core.models import ActorProfile
    from harness.core.scenario_config import load_scenario
    from harness.data.filestore import FileStoreAdapter
    from harness.llm.client import FakeLLM, LLMResponse, ToolCall, Usage
    from harness.runtime.launch import RoleLauncher
    from harness.synthetic.configs import MINI

    def call(name: str, args: dict[str, Any], n: int) -> LLMResponse:
        return LLMResponse(
            tool_calls=[ToolCall(id=f"c{n}", name=name, arguments=args)],
            model="fake",
            usage=Usage(input_tokens=10, output_tokens=5),
        )

    repo = Path(__file__).resolve().parents[2]
    cfg = load_scenario(
        repo / "tests/fixtures/scenarios/mini_synthetic.yaml", created_at=MINI.start
    )
    data = FileStoreAdapter(repo / cfg.dataset)
    llm = FakeLLM(
        [
            call("query_claims", {}, 1),
            call("declare_done", {"summary": "nothing new"}, 2),
            call("get_market_snapshot", {"contract_id": "SENATE_D"}, 3),
            call("declare_done", {"summary": "checked the market"}, 4),
        ]
    )
    event_at = MINI.start + timedelta(hours=30)
    event = doc("doc_x", 0, ["ACT_SENATE_R"]).model_copy(
        update={"created_at": event_at, "occurred_at": event_at}
    )
    with RunStore.open(tmp_path / "s.sqlite", scenario_id=cfg.scenario.id) as s:
        setup = set_up(cfg, data=data, store=s.objects, as_of=MINI.start)
        s.objects.put(
            ActorProfile(id="act_ACT_SENATE_R", created_at=MINI.start, name="R", kind="actor")
        )
        launcher = RoleLauncher(
            cfg,
            setup,
            data=data,
            store=s,
            llm=llm,
            registry=default_registry(),
            budget=BudgetMeter(cfg.scenario.budget),
            run_id=RUN,
        )
        ex = DirectiveExecutor(
            s,
            run_id=RUN,
            launcher=launcher,
            registry=default_registry(),
            budget=cfg.scenario.budget,
        )
        spawn = Spawn(
            role="stance_researcher", actor_id="act_ACT_SENATE_R", notes="doc_x is new", reason="r"
        )
        [first] = ex.execute([spawn], event=event, round=1, source="rule")
        assert first.result["run"]["status"] == "done"
        assert first.result["run"]["summary"] == "nothing new"
        assert "doc_x is new" in llm.calls[0].system
        assert f"Current time (as_of): {event_at.isoformat()}" in llm.calls[0].system
        offered = {t.name for t in llm.calls[0].tools or []}
        assert "get_market_snapshot" not in offered
        iid = first.instance_id
        out = ex.execute(
            [
                GrantTool(instance_id=iid, tool="get_market_snapshot", reason="check price"),
                Rerun(instance_id=iid, reason="look at the market"),
            ],
            event=event,
            round=2,
            source="rule",
        )
        assert [o.status for o in out] == ["executed", "executed"]
        assert "get_market_snapshot" in {t.name for t in llm.calls[2].tools or []}
        assert "Your previous run ended 'done': nothing new" in llm.calls[2].system
        calls = s.logs.tool_calls(run_id=RUN, agent_id=iid)
        assert [c.tool for c in calls] == [
            "query_claims",
            "declare_done",
            "get_market_snapshot",
            "declare_done",
        ]
        assert all(c.ok and c.as_of == event_at for c in calls)
        assert [c.agent_id for c in s.logs.llm_calls(run_id=RUN)] == [iid] * 4


def test_disabled_roles_reject_spawn_and_rerun_but_not_state_changes(store: RunStore) -> None:
    fl = FakeLauncher()
    ex = executor(store, fl)
    run(ex, [SPAWN_ALICE])
    ex.roles_disabled = "the LLM budget for the day is used up"
    out = run(
        ex,
        [
            Rerun(instance_id="stance_researcher#1", **R()),
            SPAWN_CELL,
            Redirect(instance_id="stance_researcher#1", instructions="later", **R()),
        ],
        rnd=2,
    )
    assert [o.status for o in out] == ["rejected", "rejected", "executed"]
    assert out[0].errors == ("the LLM budget for the day is used up",)
    assert len(fl.calls) == 1


# ------------------------------------------------------------------ the market attributor (4b)


def test_attributor_spawn_needs_a_driver_and_one_instance_per_driver(store: RunStore) -> None:
    fl = FakeLauncher()
    ex = executor(store, fl)
    out = run(
        ex,
        [
            Spawn(role="market_attributor", contract_id="C", **R()),
            Spawn(role="market_attributor", contract_id="C", **R()),  # same round
            Spawn(role="market_attributor", contract_id="ZZZ", **R()),  # not a driver
        ],
    )
    assert [o.status for o in out] == ["executed", "rejected", "rejected"]
    assert "this round" in out[1].errors[0] and "ZZZ" in out[2].errors[0]
    [again] = run(ex, [Spawn(role="market_attributor", contract_id="C", **R())], rnd=2)
    assert again.status == "rejected" and "use rerun" in again.errors[0]
    inst = ex.registry.get("market_attributor#1")
    assert inst is not None and inst.contract_id == "C" and ex.registry.live_for_driver("C") == inst


def test_the_attributor_runs_on_degraded_days(store: RunStore) -> None:
    fl = FakeLauncher()
    ex = executor(store, fl)
    run(ex, [Spawn(role="market_attributor", contract_id="C", **R())])
    ex.roles_disabled = "the LLM budget for the day is used up"
    out = run(
        ex,
        [Rerun(instance_id="market_attributor#1", **R()), SPAWN_ALICE],
        rnd=2,
    )
    assert [o.status for o in out] == ["executed", "rejected"]
    assert [i.role for i, _, _ in fl.calls] == ["market_attributor", "market_attributor"]


# ------------------------------------------------------------------ verifier instances (4d)


def register_independent(ex: DirectiveExecutor, iid: str = "independent_analyst#1") -> None:
    ex.register_verifier(
        iid,
        "independent_analyst",
        outcome_id="out_C_yes",
        target_id="tgt_a",
        at=T0,
        event_id=EVENT.id,
        reason="independent double estimate",
    )


def test_read_sibling_trail_is_never_grantable_to_an_independent_analyst(store: RunStore) -> None:
    from harness.runtime.directives import ROLE_NEVER_GRANTABLE

    assert "read_sibling_trail" in ROLE_NEVER_GRANTABLE["independent_analyst"]
    ex = executor(store)
    register_independent(ex)
    inst = ex.registry.get("independent_analyst#1")
    assert inst is not None and "read_sibling_trail" not in inst.tools
    [out] = run(
        ex, [GrantTool(instance_id="independent_analyst#1", tool="read_sibling_trail", **R())]
    )
    assert out.status == "rejected"
    assert "never grantable to a independent_analyst" in out.errors[0]
    inst = ex.registry.get("independent_analyst#1")
    assert inst is not None and "read_sibling_trail" not in inst.tools


def test_the_orchestrator_may_only_fire_a_verifier_instance(store: RunStore) -> None:
    ex = executor(store)
    register_independent(ex)
    outs = run(
        ex,
        [
            GrantTool(instance_id="independent_analyst#1", tool="web_search", **R()),
            Redirect(instance_id="independent_analyst#1", instructions="look at x", **R()),
            Rerun(instance_id="independent_analyst#1", **R()),
        ],
    )
    assert [o.status for o in outs] == ["rejected"] * 3
    assert all("verifier panel" in o.errors[0] for o in outs)
    [fired] = run(ex, [Fire(instance_id="independent_analyst#1", **R())], rnd=2)
    assert fired.status == "executed"


def test_read_sibling_trail_stays_grantable_to_an_ordinary_analyst(store: RunStore) -> None:
    ex = executor(store)
    run(ex, [SPAWN_CELL])
    iid = "impact_analyst#1"
    run(ex, [RevokeTool(instance_id=iid, tool="read_sibling_trail", **R())], rnd=2)
    [out] = run(ex, [GrantTool(instance_id=iid, tool="read_sibling_trail", **R())], rnd=3)
    assert out.status == "executed"


def test_registered_verifier_instances_survive_a_rebuild(store: RunStore) -> None:
    from harness.runtime.instances import RoleRegistry

    ex = executor(store)
    register_independent(ex)
    again = RoleRegistry.from_store(store, RUN)
    inst = again.get("independent_analyst#1")
    assert inst is not None and inst.role == "independent_analyst"
    assert again.live_for_cell("out_C_yes", "tgt_a") is None  # never mistaken for the analyst


def test_a_spawn_outside_a_scoped_drivers_targets_is_rejected(store: RunStore) -> None:
    """7c v3: a scoped driver's outcome has cells for its targets only."""
    from harness.core.models import DriverMarket

    mkt = store.objects.get("mkt_E")
    assert isinstance(mkt, DriverMarket)
    store.objects.put(mkt.next_version(created_at=T0, target_scope=["tgt_a"]))
    ex = executor(store)
    bad = Spawn(role="impact_analyst", outcome_id="out_E_yes", target_ids=["tgt_a", "tgt_b"], **R())
    [out] = run(ex, [bad])
    assert out.status != "executed"
    assert any("does not apply to tgt_b" in e for e in out.errors)
    good = Spawn(role="impact_analyst", outcome_id="out_E_no", target_ids=["tgt_a"], **R())
    [ok] = run(executor(store), [good], rnd=2)
    assert ok.status == "executed"
