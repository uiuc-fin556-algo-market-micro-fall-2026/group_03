"""7c v2.1: the panel passes the wide-estimate threshold to the overconfidence gate only when
``commit_to_views`` is on (the exposure estimate's minimum sd)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from harness.core.scenario_config import load_scenario
from harness.verify.panel import VerifierPanel

ROOT = Path(__file__).resolve().parents[2]


def test_wide_sd_follows_the_setting() -> None:
    cfg = load_scenario(
        ROOT / "tests/fixtures/scenarios/mini_synthetic.yaml",
        created_at=datetime(2026, 11, 2, tzinfo=UTC),
    )
    panel = VerifierPanel.__new__(VerifierPanel)
    panel.cfg = cfg
    assert panel._wide_sd() is None
    panel.cfg = replace(cfg, research=cfg.research.model_copy(update={"commit_to_views": True}))
    r, an = panel.cfg.research, panel.cfg.analysis
    assert panel._wide_sd() == r.exposure_min_sd_multiple * (an.min_prior_sd or 0.0) > 0
