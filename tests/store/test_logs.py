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
