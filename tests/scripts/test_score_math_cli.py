"""scripts/score_math.py: usage errors (the full run is `make eval`; tests/eval covers the tier)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.chdir(REPO)
    spec = importlib.util.spec_from_file_location(
        "score_math_cli", REPO / "scripts" / "score_math.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rejects_no_seeds(cli: ModuleType, tmp_path: Path) -> None:
    assert cli.main(["--seeds", "0", "--runs-dir", str(tmp_path)]) == 2
    assert not any(tmp_path.iterdir())


def test_rejects_a_missing_scenario(cli: ModuleType, tmp_path: Path) -> None:
    code = cli.main(["--seeds", "1", "--scenario", str(tmp_path / "nope.yaml")])
    assert code == 2


def test_score_rejects_a_missing_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(REPO)
    spec = importlib.util.spec_from_file_location("score_cli", REPO / "scripts" / "score.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(["--run", "nope", "--runs-dir", str(tmp_path)]) == 2
