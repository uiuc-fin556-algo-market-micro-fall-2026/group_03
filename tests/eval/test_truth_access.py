"""``harness.eval.truth_access``: truth is matched to its dataset and to the run's record."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.data.schema import read_manifest
from harness.eval.truth_access import TruthMismatch, load_truth

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_dataset"


def test_loads_the_fixture_truth() -> None:
    truth = load_truth(FIXTURE)
    assert truth.config_name == "mini" and truth.seed == 7


def test_checks_the_run_manifest() -> None:
    recorded = read_manifest(FIXTURE).model_dump(mode="json")
    assert load_truth(FIXTURE, run_manifest={"dataset_manifest": recorded}).seed == 7
    with pytest.raises(TruthMismatch, match="does not match"):
        load_truth(FIXTURE, run_manifest={"dataset_manifest": recorded | {"seed": 8}})
    with pytest.raises(TruthMismatch):
        load_truth(FIXTURE, run_manifest={})


def test_truth_of_another_dataset_is_refused(tmp_path: Path) -> None:
    copy = tmp_path / "ds"
    shutil.copytree(FIXTURE, copy)
    path = copy / "manifest.json"
    manifest = json.loads(path.read_text())
    path.write_text(json.dumps(manifest | {"seed": 99}))
    with pytest.raises(TruthMismatch, match="seed 7"):
        load_truth(copy)
