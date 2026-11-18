"""Every core object type survives put -> get unchanged, and survives reopening the file."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from store_samples import SCENARIO_ID, sample_objects

from harness.core.models import ImpactEstimate, VersionedModel
from harness.store import RunStore

SAMPLES = sample_objects()


def test_samples_cover_every_core_type() -> None:
    assert len({type(o) for o in SAMPLES}) == 12  # nine + MarketEvidence, Verification, ClaimFlag


@pytest.mark.parametrize("obj", SAMPLES, ids=lambda o: type(o).__name__)
def test_round_trip(run_store: RunStore, obj: VersionedModel) -> None:
    run_store.objects.put(obj)
    back = run_store.objects.get(obj.id)
    assert back == obj
    assert type(back) is type(obj)


def test_round_trip_after_reopen(tmp_path: Path) -> None:
    path = tmp_path / "store.sqlite"
    with RunStore.open(path, scenario_id=SCENARIO_ID) as store:
        for obj in SAMPLES:
            store.objects.put(obj)
    with RunStore.open(path, scenario_id=SCENARIO_ID) as store:
        assert [store.objects.get(o.id) for o in SAMPLES] == SAMPLES


def test_null_estimate_is_stored_as_null_not_zero(tmp_path: Path) -> None:
    path = tmp_path / "store.sqlite"
    null = next(o for o in SAMPLES if isinstance(o, ImpactEstimate))
    with RunStore.open(path, scenario_id=SCENARIO_ID) as store:
        store.objects.put(null)
    raw = sqlite3.connect(path).execute("SELECT body FROM impact_estimates").fetchone()[0]
    body = json.loads(raw)
    assert body["status"] == "no_detectable_effect"
    assert body["mean"] is None
    assert body["sd"] is None
