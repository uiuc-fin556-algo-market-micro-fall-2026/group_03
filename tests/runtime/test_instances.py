"""Role-instance registry (phase-3.md §3c) and per-instance tool permissions.

The registry is a fold over the executed rows of the ``directives`` log, so a registry rebuilt
from the store always equals the live one.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from runtime_samples import T0

from harness.runtime.instances import RoleRegistry
from harness.store import DirectiveRecord, RunStore
from harness.tools import default_registry

RUN = "run_1"
EVT = "evt_new_source_doc_1"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "s.sqlite", scenario_id="scn_test")
    try:
        yield s
    finally:
        s.close()


def rec(
    kind: str,
    instance_id: str | None,
    directive: dict[str, Any],
    result: dict[str, Any] | None = None,
    *,
    status: str = "executed",
) -> DirectiveRecord:
    return DirectiveRecord(
        run_id=RUN,
        event_id=EVT,
        round=1,
        index=0,
        kind=kind,
        status=status,  # type: ignore[arg-type]
        instance_id=instance_id,
        directive={"kind": kind, "reason": "r", **directive},
        errors=["no"] if status == "rejected" else [],
        result=result or {},
        source="rule",
        created_at=T0,
    )


def spawn_researcher(n: int = 1, actor: str = "act_a") -> DirectiveRecord:
    return rec(
        "spawn",
        f"stance_researcher#{n}",
        {"role": "stance_researcher", "actor_id": actor},
        {
            "tools": ["query_claims", "write_claim"],
            "token_cap": 1000,
            "run": {"status": "done", "summary": "first pass", "written": ["clm_1"]},
        },
    )


def history() -> list[DirectiveRecord]:
    return [
        spawn_researcher(),
        rec(
            "spawn",
            "impact_analyst#1",
            {"role": "impact_analyst", "outcome_id": "out_x", "target_ids": ["tgt_a"]},
            {"tools": ["propose_estimate"], "token_cap": 2000},
        ),
        rec("grant_tool", "stance_researcher#1", {"tool": "fetch_page"}),
        rec("revoke_tool", "stance_researcher#1", {"tool": "write_claim"}),
        rec("extend", "impact_analyst#1", {"tokens": 500}),
        rec("redirect", "impact_analyst#1", {"instructions": "check the rates channel"}),
        rec("broadcast", None, {"message": "debate tonight"}),
        rec("fire", "impact_analyst#1", {}),
        rec("broadcast", None, {"message": "after the fire"}),
        rec("grant_tool", "stance_researcher#1", {"tool": "web_search"}, status="rejected"),
    ]


def test_the_fold_tracks_every_directive_kind() -> None:
    reg = RoleRegistry()
    for r in history():
        reg.apply(r)
    a, b = reg.get("stance_researcher#1"), reg.get("impact_analyst#1")
    assert a is not None and b is not None
    assert a.role == "stance_researcher" and a.actor_id == "act_a" and a.status == "live"
    assert a.tools == frozenset({"query_claims", "fetch_page"})  # rejected grant ignored
    assert a.messages == ("debate tonight", "after the fire")
    assert a.runs == 1 and a.last_summary == "first pass" and a.written == ("clm_1",)
    assert b.status == "fired" and b.token_cap == 2500
    assert b.direction == "check the rates channel"
    assert b.messages == ("debate tonight",)  # broadcasts after the fire do not reach it
    assert b.outcome_id == "out_x" and b.target_ids == ("tgt_a",)
    assert [i.instance_id for i in reg.live()] == ["stance_researcher#1"]


def test_a_run_consumes_the_broadcasts_and_keeps_the_trail() -> None:
    reg = RoleRegistry()
    reg.apply(spawn_researcher())
    reg.apply(rec("broadcast", None, {"message": "m1"}))
    reg.apply(
        rec(
            "rerun",
            "stance_researcher#1",
            {"instance_id": "stance_researcher#1"},
            {"run": {"status": "done", "summary": "second", "written": ["clm_2", "act_a"]}},
        )
    )
    a = reg.get("stance_researcher#1")
    assert a is not None
    assert a.messages == () and a.runs == 2 and a.last_summary == "second"
    assert a.written == ("clm_1", "clm_2", "act_a")


def test_lookup_by_scope_and_next_ids() -> None:
    reg = RoleRegistry()
    assert reg.next_id("stance_researcher") == "stance_researcher#1"
    reg.apply(spawn_researcher(1, "act_a"))
    reg.apply(spawn_researcher(4, "act_b"))  # adopted ids may have gaps
    assert reg.next_id("stance_researcher") == "stance_researcher#5"
    assert reg.next_id("planner") == "planner#1"
    found = reg.live_for_actor("act_b")
    assert found is not None and found.instance_id == "stance_researcher#4"
    assert reg.live_for_actor("act_z") is None


def test_a_registry_rebuilt_from_the_store_equals_the_live_one(store: RunStore) -> None:
    live = RoleRegistry()
    for r in history():
        store.logs.log_directive(r)
        live.apply(r)
    other_run = spawn_researcher(9).model_copy(update={"run_id": "run_other"})
    store.logs.log_directive(other_run)
    rebuilt = RoleRegistry.from_store(store, RUN)
    assert rebuilt.instances() == live.instances()
    assert rebuilt.get("stance_researcher#9") is None


def test_an_executed_directive_for_an_unknown_instance_is_a_broken_log() -> None:
    with pytest.raises(LookupError, match="ghost#1"):
        RoleRegistry().apply(rec("fire", "ghost#1", {}))


# ------------------------------------------------------------------ per-instance permissions


def test_registry_with_permissions_changes_only_that_role() -> None:
    base = default_registry()
    analyst = {t.name for t in base.list_tools("impact_analyst")}
    narrowed = base.with_permissions("impact_analyst", (analyst - {"fetch_page"}) | {"web_search"})
    names = {t.name for t in narrowed.list_tools("impact_analyst")}
    assert "web_search" in names and "fetch_page" not in names
    assert narrowed.allowed("impact_analyst", "web_search")
    assert {t.name for t in narrowed.list_tools("planner")} == {
        t.name for t in base.list_tools("planner")
    }
    assert {t.name for t in base.list_tools("impact_analyst")} == analyst  # base unchanged
    with pytest.raises(ValueError, match="unknown tool"):
        base.with_permissions("impact_analyst", {"no_such_tool"})
