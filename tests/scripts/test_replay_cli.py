"""scripts/replay.py: the `make replay` entry point, driven by a scripted FakeLLM."""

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


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.chdir(REPO)
    spec = importlib.util.spec_from_file_location("replay_cli", REPO / "scripts" / "replay.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(cli: ModuleType, tmp_path: Path, *extra: str, env: dict[str, str] | None = None) -> int:
    argv = ["--scenario", SCENARIO, *WINDOW, "--runs-dir", str(tmp_path), *extra]
    code: int = cli.main(argv, llm=FakeLLM(ScriptedLLM("mini_synthetic.yaml")), env=env or {})
    return code


def test_a_short_replay_prints_its_summary(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(cli, tmp_path, "--run-id", "replay_cli", "--max-llm-calls", "40") == 0
    out = capsys.readouterr().out
    assert "run id: replay_cli" in out and "days: 2 (2026-11-02 to 2026-11-03)" in out
    assert "degraded days: none" in out and "calls of 40" in out
    run_dir = tmp_path / "replay_cli"
    m = json.loads((run_dir / "run_manifest.json").read_text())
    assert m["budget"]["max_llm_calls_per_run"] == 40 and m["finished"]
    assert m["step_seconds"] == 3600 and m["orchestrator"] == "rule"
    assert (run_dir / "store.sqlite").is_file() and (run_dir / "checkpoints").is_dir()


def test_resume_of_a_finished_run_with_other_settings_is_refused(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(cli, tmp_path, "--run-id", "r1") == 0
    with pytest.raises(SystemExit) as exc:
        run(cli, tmp_path, "--resume", "r1", "--orch", "llm")
    assert exc.value.code == 2 and "differ" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--step", "0h"], "--step must be"),
        (["--step", "ten"], "--step must be"),
        (["--edits", "nope.yaml"], "no such file"),
        (["--run-id", "a", "--resume", "b"], "different runs"),
    ],
)
def test_usage_errors(
    cli: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extra: list[str],
    message: str,
) -> None:
    with pytest.raises(SystemExit) as exc:
        run(cli, tmp_path, *extra)
    assert exc.value.code == 2 and message in capsys.readouterr().err


def test_end_before_start_is_a_usage_error(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [
        "--scenario",
        SCENARIO,
        "--start",
        "2026-11-03T00:00:00Z",
        "--end",
        "2026-11-02T00:00:00Z",
    ]
    with pytest.raises(SystemExit) as exc:
        cli.main([*argv, "--runs-dir", str(tmp_path)], llm=FakeLLM([]), env={})
    assert exc.value.code == 2 and "end must be after start" in capsys.readouterr().err


def test_refuses_to_run_with_anthropic_api_key_set(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--scenario", SCENARIO, *WINDOW, "--runs-dir", str(tmp_path)]
    with pytest.raises(SystemExit) as exc:
        cli.main(argv, env={"ANTHROPIC_API_KEY": "x"})
    err = capsys.readouterr().err
    assert exc.value.code == 2 and "ANTHROPIC_API_KEY is set" in err and "x" not in err.split()
