"""Math tier end to end on a small generated world (phase-4.md §4e). No LLM; synthetic only.

The scorer may read the truth of the datasets it generates (rule 3); these tests check its
plumbing, not the numbers (the 20-seed numbers come from ``make eval``).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from eval_world import EVAL_WORLD, scenario_file

from harness.core.models import Forecast, MarketEvidence
from harness.eval.math_tier import (
    ARM_A,
    ARM_B_BIASED,
    ARM_B_HONEST,
    FLOORS,
    MathTierError,
    MathTierSettings,
    SeedResult,
    run_seed,
)
from harness.eval.report import score_math_tier
from harness.store import RunStore
from harness.synthetic.config import SyntheticConfig

WORLD = SyntheticConfig.model_validate(EVAL_WORLD.model_dump())


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> tuple[MathTierSettings, Path]:
    root = tmp_path_factory.mktemp("math")
    s = MathTierSettings(
        config=WORLD, scenario=scenario_file(root), seeds=(0,), data_root=root / "data"
    )
    return s, root / "run"


@pytest.fixture(scope="module")
def score(world: tuple[MathTierSettings, Path]) -> dict:  # type: ignore[type-arg]
    s, run = world
    return score_math_tier(s, run, git_commit="test")


@pytest.fixture(scope="module")
def seed0(world: tuple[MathTierSettings, Path], score: dict) -> SeedResult:  # type: ignore[type-arg]
    s, run = world
    return run_seed(s, 0, run.parent / "again")


def test_writes_score_files_with_every_check(
    world: tuple[MathTierSettings, Path],
    score: dict,  # type: ignore[type-arg]
) -> None:
    _, run = world
    on_disk = json.loads((run / "score.json").read_text())
    assert on_disk["checks"].keys() == {
        "recovery",
        "null_control",
        "coverage_gap",
        "coverage_combined",
        "confounding",
    }
    assert on_disk["passed"] == all(c["passed"] for c in on_disk["checks"].values())
    md = (run / "score.md").read_text()
    for heading in ("## The four checks", "## Power", "## `min_prior_sd`", "## Low-signal"):
        assert heading in md
    assert on_disk["seeds"] == [0]
    assert set(on_disk["min_prior_sd_judgement"]) == {"none", "0.01", "0.02", "0.03"}
    assert on_disk["min_prior_sd"] == 0.02


def test_runs_the_attributor_for_every_target_of_every_handled_move(
    world: tuple[MathTierSettings, Path],
    score: dict,  # type: ignore[type-arg]
) -> None:
    _, run = world
    with RunStore.open(run / "seeds" / "s0.sqlite", scenario_id="scn_mini_synthetic") as store:
        evidence = store.objects.query(MarketEvidence)
        moves = score["per_seed"][0]["moves"]
        assert moves["handled"] >= 1
        versions = sum(len(store.objects.history(e.id)) for e in evidence)
        # 4 targets per handled move of a driver: every target depends on every driver
        assert versions == 4 * moves["handled"]
        assert {e.target_id for e in evidence} == {
            "tgt_SYN_ENRG",
            "tgt_SYN_XXUT",
            "tgt_SYN_WEAK",
            "tgt_SYN_NUL1",
        }
        forecasts = store.objects.query(Forecast)
        assert len(forecasts) == 4


def test_arm_a_is_null_unless_market_evidence_was_combined(seed0: SeedResult) -> None:
    accepted = {c.ticker for c in seed0.cells if c.accepted}
    assert accepted, "seed 0 of the test world has passed evidence (else this test is vacuous)"
    for f in seed0.forecasts:
        if f.arm != ARM_A:
            continue
        if f.ticker in accepted:
            assert f.status == "estimated" and f.method == "bayesian_market_led"
        else:
            assert f.status == "no_detectable_effect" and f.low is None
    for c in seed0.cells:
        assert (c.gap_mean is not None) == c.accepted
        if c.accepted:
            assert c.status == "passed"


def test_arm_b_has_every_floor_and_true_values(seed0: SeedResult) -> None:
    for arm in (ARM_B_HONEST, ARM_B_BIASED):
        for floor in FLOORS:
            rows = [f for f in seed0.forecasts if f.arm == arm and f.floor == floor]
            assert len(rows) == 4 and all(f.status == "estimated" for f in rows)
    nul = [f for f in seed0.forecasts if f.ticker == "SYN_NUL1"]
    assert {f.true_value for f in nul} == {0.0}
    effect = [f for f in seed0.forecasts if f.ticker == "SYN_ENRG"]
    assert len({f.true_value for f in effect}) == 1 and effect[0].true_value != 0.0


def test_is_deterministic(
    world: tuple[MathTierSettings, Path],
    score: dict,
    seed0: SeedResult,  # type: ignore[type-arg]
) -> None:
    s, run = world
    again = run_seed(s, 0, run.parent / "third")
    assert again.cells == seed0.cells
    assert again.forecasts == seed0.forecasts
    assert again.versions == seed0.versions
    assert again.pulls == seed0.pulls


def test_shock_bars_and_versions_are_recorded(seed0: SeedResult) -> None:
    assert len(seed0.shocks) == 1
    assert seed0.versions and all(v.seed == 0 for v in seed0.versions)


def test_refuses_simple_aggregation(tmp_path: Path) -> None:
    path = tmp_path / "simple.yaml"
    text = scenario_file(tmp_path).read_text().replace("aggregation: bayesian", "")
    path.write_text(text)
    s = MathTierSettings(config=WORLD, scenario=path, seeds=(0,), data_root=tmp_path / "d")
    with pytest.raises(MathTierError, match="bayesian"):
        run_seed(s, 0, tmp_path / "r")


def test_reuses_a_matching_dataset_and_regenerates_another(
    world: tuple[MathTierSettings, Path],
    score: dict,  # type: ignore[type-arg]
) -> None:
    s, _ = world
    from harness.eval.math_tier import seed_dataset

    path = seed_dataset(s.config, 0, s.data_root)
    stamp = (path / "manifest.json").stat().st_mtime_ns
    assert seed_dataset(s.config, 0, s.data_root) == path
    assert (path / "manifest.json").stat().st_mtime_ns == stamp
    other = replace(s, config=WORLD.model_copy(update={"name": WORLD.name}))
    assert seed_dataset(other.config, 0, s.data_root) == path


def test_calibration_diagnostics_rebuild_the_forecast_exactly(
    world: tuple[MathTierSettings, Path],
    score: dict,  # type: ignore[type-arg]
) -> None:
    s, run = world
    r = run_seed(replace(s, calibration=True), 0, run.parent / "calib")
    assert r.calibration and all(c["rebuilt_matches"] for c in r.calibration)
    for c in r.calibration:
        assert 0.0 <= c["sbc_band"] <= 1.0 and 0.0 <= c["sbc_face_value"] <= 1.0
        assert c["width_band_off"] <= 1.02 * c["width"]  # the band does not narrow (MC noise aside)
    assert r.forecasts == run_seed(s, 0, run.parent / "plain").forecasts  # diagnostics only
