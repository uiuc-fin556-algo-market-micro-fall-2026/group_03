"""Call-log tables: tool_calls, llm_calls, runs (phase-2.md §2a). Append-only like the objects."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError
from store_samples import sample_llm_call, sample_run, sample_tool_call

from harness.store import RunStore, StoreError, ToolCallRecord


def test_tool_calls_round_trip_in_insertion_order(run_store: RunStore) -> None:
    logs = run_store.logs
    a = sample_tool_call(tool="search_markets")
    b = sample_tool_call(tool="fetch_page", ok=False, error="permission denied: fetch_page")
    c = sample_tool_call(run_id="run_2", role="planner")
    for rec in (a, b, c):
        logs.log_tool_call(rec)
    assert logs.tool_calls() == [a, b, c]  # same created_at: insertion order decides
    assert logs.tool_calls(run_id="run_1") == [a, b]
    assert logs.tool_calls(role="planner") == [c]
    assert logs.tool_calls(tool="fetch_page") == [b]
    assert logs.tool_calls(ok=False) == [b]


def test_llm_calls_round_trip(run_store: RunStore) -> None:
    logs = run_store.logs
    a = sample_llm_call()
    b = sample_llm_call(
        role="impact_analyst", tokens_in=None, tokens_out=None, ok=False, error="timeout"
    )
    logs.log_llm_call(a)
    logs.log_llm_call(b)
    assert logs.llm_calls() == [a, b]
    assert logs.llm_calls(role="impact_analyst") == [b]
    assert logs.llm_calls(run_id="run_other") == []


def test_run_record_round_trip_and_unique(run_store: RunStore) -> None:
    logs = run_store.logs
    rec = sample_run()
    logs.record_run(rec)
    assert logs.run("run_1") == rec
    assert logs.run("run_nope") is None
    with pytest.raises(StoreError, match="already recorded"):
        logs.record_run(sample_run(config_hash="f" * 64))
    assert logs.run("run_1") == rec


def test_duplicate_call_id_rejected(run_store: RunStore) -> None:
    rec = sample_tool_call()
    run_store.logs.log_tool_call(rec)
    with pytest.raises(StoreError, match="already logged"):
        run_store.logs.log_tool_call(rec)


def test_call_ids_are_generated_and_distinct() -> None:
    a, b = sample_tool_call(), sample_tool_call()
    assert a.id.startswith("tcl_") and b.id.startswith("tcl_") and a.id != b.id
    assert sample_llm_call().id.startswith("llc_")


@pytest.mark.parametrize("make", [sample_tool_call, sample_llm_call], ids=["tool_call", "llm_call"])
def test_ok_and_error_must_agree(make: object) -> None:
    builder = make  # type: ignore[assignment]
    with pytest.raises(ValidationError, match="error"):
        builder(ok=True, error="boom")  # type: ignore[operator]
    with pytest.raises(ValidationError, match="error"):
        builder(ok=False, error=None)  # type: ignore[operator]


def test_records_reject_naive_datetimes_and_bad_values() -> None:
    naive = datetime(2026, 10, 1, 12, 0)
    with pytest.raises(ValidationError):
        sample_tool_call(as_of=naive)
    with pytest.raises(ValidationError):
        sample_llm_call(created_at=naive)
    with pytest.raises(ValidationError):
        sample_tool_call(latency_ms=-1.0)
    with pytest.raises(ValidationError):
        sample_llm_call(tokens_in=-5)
    with pytest.raises(ValidationError):
        sample_run(config_hash="not-a-hash")
    with pytest.raises(ValidationError):
        ToolCallRecord.model_validate(sample_tool_call().model_dump() | {"surprise": 1})


def test_log_records_are_not_core_objects(run_store: RunStore) -> None:
    """Logs go through ``logs``; ``objects.put`` refuses them."""
    with pytest.raises(StoreError):
        run_store.objects.put(sample_tool_call())  # type: ignore[arg-type]


def test_tool_call_agent_id_and_requested_as_of(run_store: RunStore) -> None:
    from store_samples import T0, T1

    plain = sample_tool_call()
    assert plain.agent_id == "stance_researcher#1" and plain.as_of_requested is None
    clipped = sample_tool_call(as_of=T0, as_of_requested=T1)
    run_store.logs.log_tool_call(clipped)
    assert run_store.logs.tool_calls(agent_id="stance_researcher#1") == [clipped]
    assert run_store.logs.tool_calls(agent_id="other#1") == []
    assert sample_tool_call(agent_id=None).agent_id is None


def test_llm_call_agent_id(run_store: RunStore) -> None:
    rec = sample_llm_call()
    run_store.logs.log_llm_call(rec)
    assert rec.agent_id == "planner#1"
    assert run_store.logs.llm_calls(agent_id="planner#1") == [rec]
    assert run_store.logs.llm_calls(agent_id="other#1") == []


# ------------------------------------------------------------------ event routes (phase 3b)


def test_routes_round_trip_in_insertion_order(run_store: RunStore) -> None:
    from store_samples import sample_route

    logs = run_store.logs
    a = sample_route()
    b = sample_route(
        event_id="evt_market_move_c1_20261001T130000Z",
        status="merged",
        merged_into=a.event_id,
        reason="continues the handled move",
        tags=[],
        context={},
    )
    c = sample_route(
        event_id="evt_new_source_d1", kind="new_source", status="dropped", reason="duplicate"
    )
    for rec in (a, b, c):
        logs.log_route(rec)
    assert logs.routes() == [a, b, c]
    assert logs.routes(status="merged") == [b]
    assert logs.routes(kind="new_source") == [c]
    assert logs.routes(event_id=a.event_id) == [a]
    assert logs.routes(run_id="run_other") == []


def test_same_event_may_be_routed_again(run_store: RunStore) -> None:
    """A resume can re-poll a step: the second route of an event is a new row, not an error."""
    from store_samples import sample_route

    first = sample_route()
    again = sample_route(status="dropped", reason="already routed")
    run_store.logs.log_route(first)
    run_store.logs.log_route(again)
    assert run_store.logs.routes(event_id=first.event_id) == [first, again]


def test_route_status_fields_must_agree() -> None:
    from store_samples import sample_route

    with pytest.raises(ValidationError, match="merged_into"):
        sample_route(status="merged", reason="x")
    with pytest.raises(ValidationError, match="merged_into"):
        sample_route(merged_into="evt_other")
    with pytest.raises(ValidationError, match="reason"):
        sample_route(status="dropped")
    with pytest.raises(ValidationError, match="reason"):
        sample_route(status="merged", merged_into="evt_other", reason="  ")
    with pytest.raises(ValidationError):
        sample_route(status="ignored")
    with pytest.raises(ValidationError):
        sample_route(event_id="not_an_event")
    with pytest.raises(ValidationError):
        sample_route(created_at=datetime(2026, 10, 1, 12, 0))


# ------------------------------------------------------------------ directives, escalations (3c)


def test_directives_round_trip_in_insertion_order(run_store: RunStore) -> None:
    from store_samples import sample_directive

    logs = run_store.logs
    a = sample_directive()
    b = sample_directive(
        index=1,
        kind="grant_tool",
        status="rejected",
        errors=["submit_plan is never grantable"],
        directive={"kind": "grant_tool", "tool": "submit_plan", "reason": "x"},
    )
    c = sample_directive(event_id="evt_heartbeat_x", kind="noop", instance_id=None, source="llm")
    for rec in (a, b, c):
        logs.log_directive(rec)
    assert logs.directives() == [a, b, c]
    assert logs.directives(status="rejected") == [b]
    assert logs.directives(event_id="evt_heartbeat_x") == [c]
    assert logs.directives(instance_id="stance_researcher#1") == [a, b]
    assert logs.directives(run_id="run_other") == []


def test_directive_status_and_errors_must_agree() -> None:
    from store_samples import sample_directive

    with pytest.raises(ValidationError, match="errors"):
        sample_directive(status="rejected")
    with pytest.raises(ValidationError, match="errors"):
        sample_directive(errors=["boom"])
    with pytest.raises(ValidationError):
        sample_directive(round=0)
    with pytest.raises(ValidationError):
        sample_directive(source="someone")
    with pytest.raises(ValidationError):
        sample_directive(event_id="nope")


def test_escalations_round_trip_and_unique(run_store: RunStore) -> None:
    from store_samples import sample_escalation

    logs = run_store.logs
    a = sample_escalation()
    b = sample_escalation(id="esc_evt_x_1", event_id="evt_x", links=[])
    logs.log_escalation(a)
    logs.log_escalation(b)
    assert logs.escalations() == [a, b]
    assert logs.escalations(event_id="evt_x") == [b]
    assert a.status == "open"
    with pytest.raises(StoreError, match="already logged"):
        logs.log_escalation(a)
    with pytest.raises(ValidationError):
        sample_escalation(id="bad_id")
    with pytest.raises(ValidationError, match="reason"):
        sample_escalation(reason="  ")


# ------------------------------------------------------------------ changelog (3d)


def test_changelog_round_trip_and_unique(run_store: RunStore) -> None:
    from store_samples import sample_changelog

    logs = run_store.logs
    a = sample_changelog()
    b = sample_changelog(
        id="chg_evt_heartbeat_x",
        event_id="evt_heartbeat_x",
        changes=[a.changes[0].model_copy(update={"kind": "minor", "reasons": []})],
        material=False,
    )
    logs.log_changelog(a)
    logs.log_changelog(b)
    assert logs.changelog() == [a, b]
    assert logs.changelog(material=True) == [a]
    assert logs.changelog(event_id="evt_heartbeat_x") == [b]
    with pytest.raises(StoreError, match="already logged"):
        logs.log_changelog(a)


def test_changelog_material_flag_must_match_the_changes() -> None:
    from store_samples import sample_changelog

    with pytest.raises(ValidationError, match="material"):
        sample_changelog(material=False)
    with pytest.raises(ValidationError):
        sample_changelog(changes=[])
    with pytest.raises(ValidationError):
        sample_changelog(id="log_1")
    with pytest.raises(ValidationError, match="why"):
        sample_changelog(why=" ")


# ------------------------------------------------------------------ replay days (3e)


def test_replay_days_round_trip_and_unique(run_store: RunStore) -> None:
    from store_samples import T0, T1

    from harness.store import ReplayDayRecord

    a = ReplayDayRecord(
        run_id="run_1",
        day="2026-10-01",
        clock_time=T1,
        events_seen=5,
        events_handled=3,
        llm_calls=7,
        tokens=900,
        degraded_at=T0,
        checkpoint="checkpoints/2026-10-01.sqlite",
        created_at=T1,
    )
    run_store.logs.log_replay_day(a)
    assert run_store.logs.replay_days(run_id="run_1") == [a]
    with pytest.raises(StoreError, match="already logged"):
        run_store.logs.log_replay_day(a)
    with pytest.raises(ValidationError):
        ReplayDayRecord.model_validate(a.model_dump() | {"day": "Oct 1"})
    with pytest.raises(ValidationError):
        ReplayDayRecord.model_validate(a.model_dump() | {"events_handled": 9})  # > seen
