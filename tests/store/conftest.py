"""Shared fixture for the object-store tests: a fresh run store per test."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from store_samples import SCENARIO_ID

from harness.store import RunStore


@pytest.fixture
def run_store(tmp_path: Path) -> Iterator[RunStore]:
    store = RunStore.open(tmp_path / "run_1" / "store.sqlite", scenario_id=SCENARIO_ID)
    try:
        yield store
    finally:
        store.close()
