"""scripts/run_static.py: the `make run-static` entry point, driven by a scripted FakeLLM."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from scripted import ScriptedLLM

from harness.agents.report_check import CheckResult
from harness.llm.client import FakeLLM

REPO = Path(__file__).resolve().parents[2]
SCENARIO = "tests/fixtures/scenarios/mini_synthetic.yaml"
AS_OF = "2026-11-03T12:00:00Z"


def load_cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_static", REPO / "scripts" / "run_static.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.chdir(REPO)  # the scenario's dataset path is relative to the repo root
    return load_cli()


def main(cli: ModuleType, tmp_path: Path, *extra: str) -> int:
    argv = ["--scenario", SCENARIO, "--as-of", AS_OF, "--runs-dir", str(tmp_path), *extra]
    llm = FakeLLM(ScriptedLLM("mini_synthetic.yaml"))
    code: int = cli.main(argv, llm=llm, env={})
    return code


def test_prints_run_id_budget_and_report_path(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(cli, tmp_path) == 0
    out = capsys.readouterr().out.splitlines()
    run_line = next(ln for ln in out if ln.startswith("run id: "))
    run_id = run_line.removeprefix("run id: ")
    assert run_id.startswith("run_")
    assert any(ln.startswith("budget: ") and "LLM calls" in ln for ln in out)
    report = tmp_path / run_id / "report.md"
    assert f"report: {report}" in out and report.is_file()
    assert (tmp_path / run_id / "report.json").is_file()
    assert any(ln == "report check: ok" for ln in out)


def test_overrides_are_applied_and_recorded(cli: ModuleType, tmp_path: Path, capsys: Any) -> None:
    assert main(cli, tmp_path, "--max-llm-calls", "3") == 0
    run_id = next(
        ln.removeprefix("run id: ")
        for ln in capsys.readouterr().out.splitlines()
        if ln.startswith("run id: ")
    )
    js = json.loads((tmp_path / run_id / "report.json").read_text())
    assert js["run_info"]["overrides"] == {"max_llm_calls_per_run": 3}
    assert js["run_info"]["budget"]["llm_calls"] == 3


def test_override_changes_the_config_hash(cli: ModuleType) -> None:
    path = REPO / SCENARIO
    plain = cli.config_hash(path, {})
    assert plain == cli.config_hash(path, {})
    assert plain != cli.config_hash(path, {"max_llm_calls_per_run": 3})


def test_failed_check_exits_non_zero(
    cli: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    import harness.agents.static_run as static_run

    monkeypatch.setattr(static_run, "check_report", lambda md, store: CheckResult(["boom"]))
    assert main(cli, tmp_path) == 1
    out = capsys.readouterr().out
    assert "report check: FAILED" in out and "boom" in out


@pytest.mark.parametrize("as_of", ["2026-11-03T12:00:00", "not-a-time"])
def test_bad_as_of_is_a_usage_error(cli: ModuleType, tmp_path: Path, as_of: str) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(
            ["--scenario", SCENARIO, "--as-of", as_of, "--runs-dir", str(tmp_path)],
            llm=FakeLLM([]),
            env={},
        )
    assert exc.value.code == 2


def test_bad_concurrency_setting_is_an_error(cli: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(
            ["--scenario", SCENARIO, "--as-of", AS_OF, "--runs-dir", str(tmp_path)],
            llm=FakeLLM([]),
            env={"HARNESS_LLM_MAX_CONCURRENCY": "zero"},
        )
    assert exc.value.code == 2
