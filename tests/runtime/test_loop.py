"""Bus + router + orchestrated handler over a short event sequence (phase-3.md §3b-3c)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from runtime_samples import (
    T0,
    FakeLauncher,
    StubData,
    beat,
    doc,
    edit,
    markets_for_world,
    move,
    world,
)

from harness.core.budget import BudgetMeter
from harness.core.models import Budget, Event, ImpactEstimate, TriggerRules
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse, ToolCall, Usage
from harness.runtime.bus import EventBus
from harness.runtime.directives import DirectiveExecutor, Spawn
from harness.runtime.orchestrator import LLMOrchestrator, OrchestratedHandler, RuleOrchestrator
from harness.runtime.router import Router
from harness.store import RunStore
from harness.tools import default_registry

RUN = "run_loop"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "s.sqlite", scenario_id="scn_test")
    world(s)
    est = s.objects.get("est_2")  # cites a claim about alice; written by the setup analyst
    assert isinstance(est, ImpactEstimate)
    s.objects.put(
        est.next_version(created_at=T0 + timedelta(hours=3), created_by="impact_analyst#1")
    )
    try:
        yield s
    finally:
        s.close()


def events() -> list[Event]:
    return [
        move("C", 10, 0.40, 0.46),
        doc("doc_1", 10.2, ["alice"]),
        move("C", 11, 0.42, 0.48),  # merged by the router: no directives
        doc("doc_1", 11.5, ["alice"], event_id="evt_new_source_doc_1_b"),  # dropped
        beat(12),
        edit(13),
    ]


def build(
    store: RunStore, orchestrator_kind: str, llm: FakeLLM | None = None
) -> tuple[EventBus, FakeLauncher]:
    launcher = FakeLauncher(written=["act_alice"])
    ex = DirectiveExecutor(
        store,
        run_id=RUN,
        launcher=launcher,
        registry=default_registry(),
        budget=Budget(per_event=10_000, per_day=50_000),
    )
    ex.adopt(
        "impact_analyst#1",
        Spawn(role="impact_analyst", outcome_id="out_D_yes", target_ids=["tgt_b"], reason="setup"),
        run=None,
        at=T0,
    )
    rule = RuleOrchestrator(store)
    orch = rule
    if orchestrator_kind == "llm":
        assert llm is not None
        orch = LLMOrchestrator(  # type: ignore[assignment]
            llm=llm,
            store=store,
            run_id=RUN,
            budget=BudgetMeter(Budget()),
            rule=rule,
            scenario="Question: loop test",
        )
    router = Router(store, StubData(markets_for_world()), run_id=RUN, rules=TriggerRules())  # type: ignore[arg-type]
    return EventBus(store, router, OrchestratedHandler(orch, ex)), launcher


def test_the_rule_loop_over_a_mixed_sequence(store: RunStore) -> None:
    bus, launcher = build(store, "rule")
    evs = events()
    bus.publish(evs)
    asyncio.run(bus.drain())
    by_event = {
        e.id: [
            (r.round, r.kind, r.status) for r in store.logs.directives(run_id=RUN, event_id=e.id)
        ]
        for e in evs
    }
    assert by_event == {
        evs[0].id: [(1, "spawn", "executed"), (2, "noop", "executed")],  # the attributor (4b)
        evs[1].id: [(1, "spawn", "executed"), (2, "rerun", "executed"), (3, "noop", "executed")],
        evs[2].id: [],  # merged
        evs[3].id: [],  # dropped
        evs[4].id: [(1, "spawn", "executed"), (2, "noop", "executed")],  # est_1: no writer
        evs[5].id: [(1, "spawn", "executed"), (2, "noop", "executed")],  # planner; no new actor
    }
    ran = [(i.instance_id, at) for i, _, at in launcher.calls]
    assert [r[0] for r in ran] == [
        "market_attributor#1",
        "stance_researcher#1",
        "impact_analyst#1",
        "impact_analyst#2",
        "planner#1",
    ]
    stamps = {e.id: e.created_at for e in evs}
    assert [at for _, at in ran] == [stamps[evs[0].id]] + [stamps[evs[1].id]] * 2 + [
        stamps[evs[4].id],
        stamps[evs[5].id],
    ]


def test_the_rule_loop_is_deterministic(tmp_path: Path, store: RunStore) -> None:
    bus, _ = build(store, "rule")
    bus.publish(events())
    asyncio.run(bus.drain())
    first = [r.model_dump() for r in store.logs.directives(run_id=RUN)]
    with RunStore.open(tmp_path / "again.sqlite", scenario_id="scn_test") as other:
        world(other)
        est = other.objects.get("est_2")
        assert isinstance(est, ImpactEstimate)
        other.objects.put(
            est.next_version(created_at=T0 + timedelta(hours=3), created_by="impact_analyst#1")
        )
        bus2, _ = build(other, "rule")
        bus2.publish(events())
        asyncio.run(bus2.drain())
        assert [r.model_dump() for r in other.logs.directives(run_id=RUN)] == first


def test_the_llm_loop_calls_once_per_research_event_when_it_says_noop(store: RunStore) -> None:
    def script(req: LLMRequest) -> LLMResponse:
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="c",
                    name="submit_directives",
                    arguments={"directives": [{"kind": "noop", "reason": "watching"}]},
                )
            ],
            model="fake",
            usage=Usage(input_tokens=50, output_tokens=10),
        )

    llm = FakeLLM(script)
    bus, launcher = build(store, "llm", llm)
    bus.publish(events())
    asyncio.run(bus.drain())
    handled = [r.event_id for r in store.logs.routes(run_id=RUN, status="handled")]
    assert len(handled) == 4 and len(llm.calls) == 3  # the market move needs no LLM (3d)
    recs = store.logs.directives(run_id=RUN)
    moves = [r for r in recs if r.event_id.startswith("evt_market_move")]
    assert [(r.kind, r.source) for r in moves] == [("spawn", "rule"), ("noop", "rule")]
    others = [r for r in recs if r.source != "setup" and r not in moves]
    assert [(r.event_id, r.kind, r.source) for r in others] == [
        (e, "noop", "llm") for e in handled if not e.startswith("evt_market_move")
    ]
    assert [i.role for i, _, _ in launcher.calls] == ["market_attributor"]
