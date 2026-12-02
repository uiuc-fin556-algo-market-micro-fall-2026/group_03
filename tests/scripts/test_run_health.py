"""scripts/run_health.py on short scripted replays (phase 7c plumbing check)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from scripted import ScriptedLLM

from harness.llm.client import FakeLLM

REPO = Path(__file__).resolve().parents[2]
SCENARIO = "tests/fixtures/scenarios/mini_synthetic.yaml"
WINDOW = ["--start", "2026-11-02T20:00:00Z", "--end", "2026-11-03T04:00:00Z"]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def clis(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, ModuleType]:
    monkeypatch.chdir(REPO)
    return _load("replay"), _load("run_health")


def _replay(replay: ModuleType, tmp_path: Path, run_id: str, *extra: str) -> Path:
    argv = ["--scenario", SCENARIO, *WINDOW, "--runs-dir", str(tmp_path), "--run-id", run_id]
    llm = FakeLLM(ScriptedLLM("mini_synthetic.yaml"))
    assert replay.main([*argv, *extra], llm=llm, env={}) == 0
    return tmp_path / run_id


def test_a_clean_run_reports_nothing_and_no_forecast_values(
    clis: tuple[ModuleType, ModuleType], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    replay, health = clis
    run_dir = _replay(replay, tmp_path, "ok", "--max-llm-calls", "200")
    capsys.readouterr()
    h = health.health(run_dir)
    assert h["finished"] and h["degraded_days"] == []
    assert sum(h["models"].values()) == h["llm_calls"]
    assert not any(h["budget_fallbacks"].values())
    assert h["look_ahead"]["clipped_as_of_requests"] == 0
    code = health.main([str(run_dir), "--json"])
    out = json.loads(capsys.readouterr().out)
    text = json.dumps(out)
    for word in ("mean", "ci_low", "ci_high", "estimated", "no_detectable_effect", "sd"):
        assert f'"{word}"' not in text  # no forecast field is ever printed
    assert code == (1 if health.problems(h) else 0)


def test_a_capped_run_reports_its_budget_fallbacks(
    clis: tuple[ModuleType, ModuleType], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    replay, health = clis
    run_dir = _replay(replay, tmp_path, "capped", "--max-llm-calls", "12")
    capsys.readouterr()
    h = health.health(run_dir)
    assert h["degraded_days"] and h["budget_fallbacks"]["rejected_directives"]
    assert "budget fallbacks" in health.problems(h)
    assert health.main([str(run_dir)]) == 1
    assert "result: to look at:" in capsys.readouterr().out


def test_usage_error_without_a_run(clis: tuple[ModuleType, ModuleType], tmp_path: Path) -> None:
    _, health = clis
    with pytest.raises(SystemExit) as exc:
        health.main([str(tmp_path)])
    assert exc.value.code == 2
