"""Shared fixtures for the verifier tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from verify_samples import SCENARIO_ID, world

from harness.core.models import Claim
from harness.store import RunStore


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "run_test" / "store.sqlite", scenario_id=SCENARIO_ID)
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def claims(store: RunStore) -> list[Claim]:
    return world(store)
