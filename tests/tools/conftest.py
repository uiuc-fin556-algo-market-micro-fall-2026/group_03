"""Shared fixtures for the tool-layer tests: a run store and a context on the mini fixture."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tools_samples import SCENARIO_ID, make_context

from harness.store import RunStore
from harness.tools.context import ToolContext


@pytest.fixture
def run_store(tmp_path: Path) -> Iterator[RunStore]:
    store = RunStore.open(tmp_path / "run_test" / "store.sqlite", scenario_id=SCENARIO_ID)
    try:
        yield store
    finally:
        store.close()


@pytest.fixture
def ctx(run_store: RunStore) -> ToolContext:
    return make_context(run_store)
