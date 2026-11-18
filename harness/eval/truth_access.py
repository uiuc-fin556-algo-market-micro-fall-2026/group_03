"""The only module of the scorer that reads the sealed ground truth (CLAUDE.md rule 3).

Everything else in ``harness/eval`` receives a :class:`~harness.synthetic.truth.Truth` from here
(``tests/test_truth_sealed.py`` enforces it). The truth is matched against the dataset's
manifest (and, for a run, against the dataset manifest the run recorded), so a score can never
silently compare a run with the truth of another dataset.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness.data.schema import Manifest, read_manifest
from harness.synthetic.truth import Truth, read_truth

__all__ = ["Truth", "TruthMismatch", "load_truth"]


class TruthMismatch(ValueError):
    """The truth, the dataset and the run do not belong together."""


def load_truth(dataset_dir: Path | str, *, run_manifest: Mapping[str, Any] | None = None) -> Truth:
    """The truth of the synthetic dataset at ``dataset_dir``.

    ``run_manifest``: a run's ``run_manifest.json``; its ``dataset_manifest`` must equal the
    dataset's manifest.
    """
    manifest = read_manifest(dataset_dir)
    if manifest.source != "synthetic":
        raise TruthMismatch(f"{dataset_dir}: a {manifest.source} dataset has no planted truth")
    if run_manifest is not None:
        recorded = run_manifest.get("dataset_manifest")
        if recorded is None or Manifest.model_validate_json(json.dumps(recorded)) != manifest:
            raise TruthMismatch(
                f"{dataset_dir}: the run's dataset manifest does not match this dataset"
            )
    truth = read_truth(dataset_dir)
    if truth.config_name != manifest.dataset_id or truth.seed != manifest.seed:
        raise TruthMismatch(
            f"{dataset_dir}: truth ({truth.config_name}, seed {truth.seed}) does not match "
            f"the manifest ({manifest.dataset_id}, seed {manifest.seed})"
        )
    return truth
