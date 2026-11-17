"""Canonical store digest (phase-3.md §3e): equal stores, equal digests, whatever the row ids."""

from __future__ import annotations

from pathlib import Path

from store_samples import SCENARIO_ID, sample_llm_call, sample_objects, sample_tool_call

from harness.store import RunStore
from harness.store.digest import store_digest


def fill(path: Path, *, latency: float = 1.0, mean_shift: float = 0.0) -> str:
    with RunStore.open(path, scenario_id=SCENARIO_ID) as s:
        for obj in sample_objects():
            if mean_shift and obj.id.startswith("est_"):
                obj = obj.model_copy(update={"rationale": f"shifted {mean_shift}"})
            s.objects.put(obj)
        s.logs.log_tool_call(sample_tool_call(latency_ms=latency))  # random tcl_ id
        s.logs.log_llm_call(sample_llm_call(latency_ms=latency))
        return store_digest(s)


def test_equal_content_gives_equal_digests(tmp_path: Path) -> None:
    a = fill(tmp_path / "a.sqlite")
    b = fill(tmp_path / "b.sqlite", latency=99.0)  # other row ids and latencies
    assert a == b and len(a) == 64


def test_a_changed_body_changes_the_digest(tmp_path: Path) -> None:
    assert fill(tmp_path / "a.sqlite") != fill(tmp_path / "b.sqlite", mean_shift=1.0)


def test_an_extra_row_changes_the_digest(tmp_path: Path) -> None:
    a = fill(tmp_path / "a.sqlite")
    with RunStore.open(tmp_path / "a.sqlite", scenario_id=SCENARIO_ID) as s:
        s.logs.log_tool_call(sample_tool_call())
        assert store_digest(s) != a
