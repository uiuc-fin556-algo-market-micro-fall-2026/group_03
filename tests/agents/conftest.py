"""Shared fixtures for the agent tests: a run store on the mini fixture."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

# Reuse the tool-layer test helpers (tools_samples) for the context on the mini fixture.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from tools_samples import SCENARIO_ID  # noqa: E402

from harness.store import RunStore  # noqa: E402


@pytest.fixture
def run_store(tmp_path: Path) -> Iterator[RunStore]:
    store = RunStore.open(tmp_path / "run_test" / "store.sqlite", scenario_id=SCENARIO_ID)
    try:
        yield store
    finally:
        store.close()
