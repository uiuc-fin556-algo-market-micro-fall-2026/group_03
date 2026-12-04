"""scripts/replay.py: the `make replay` entry point, driven by a scripted FakeLLM."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from scripted import ScriptedLLM

from harness.llm.client import FakeLLM
from harness.store import RunStore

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


# ------------------------------------------------------------------ phase 4e: --dataset, --from-run

PARENT = ["--start", "2026-11-02T20:00:00Z", "--end", "2026-11-03T00:00:00Z"]


def run_argv(cli: ModuleType, argv: list[str]) -> int:
    code: int = cli.main(argv, llm=FakeLLM(ScriptedLLM("mini_synthetic.yaml")), env={})
    return code


def test_a_fork_continues_the_parent_like_an_uninterrupted_run(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = tmp_path / "runs"
    base = ["--scenario", SCENARIO, "--runs-dir", str(runs)]
    assert run_argv(cli, [*base, *PARENT, "--run-id", "parent"]) == 0
    parent_files = {
        p.relative_to(runs / "parent"): p.read_bytes()
        for p in sorted((runs / "parent").rglob("*"))
        if p.is_file()
    }
    capsys.readouterr()
    end = "2026-11-03T04:00:00Z"
    # A fork's run caps count its own calls on top of the parent's. Its only intended difference
    # from one uninterrupted run is that budget; choose caps that add up to the scenario's.
    with RunStore.open(
        runs / "parent" / "checkpoints" / "2026-11-02.sqlite", scenario_id="scn_mini_synthetic"
    ) as s:
        spent = s.logs.llm_calls(run_id="parent")
    calls = str(100 - len(spent))
    tokens = str(500_000 - sum((c.tokens_in or 0) + (c.tokens_out or 0) for c in spent))
    caps = ["--max-llm-calls", calls, "--max-tokens", tokens]
    fork = [*base, "--end", end, "--from-run", "parent", "--run-id", "fork", *caps]
    assert run_argv(cli, fork) == 0
    out = capsys.readouterr().out
    assert "run id: fork (store run id parent)" in out and "forked from parent:" in out
    m = json.loads((runs / "fork" / "run_manifest.json").read_text())
    assert m["run_id"] == "parent" and m["end"] == end and m["finished"]
    f = m["forked_from"]
    assert f["run"] == "parent" and f["checkpoint"] == "2026-11-02.sqlite"
    assert f["clock_time"] == "2026-11-03T00:00:00Z" and f["llm_calls"] > 0
    assert "reaggregated" not in f  # same config: nothing is re-aggregated at the fork
    # the parent is untouched
    after = {
        p.relative_to(runs / "parent"): p.read_bytes()
        for p in sorted((runs / "parent").rglob("*"))
        if p.is_file()
    }
    assert after == parent_files
    # same final state as one run over the whole window (same store run id)
    other = tmp_path / "other"
    whole = ["--scenario", SCENARIO, "--runs-dir", str(other), *WINDOW, "--run-id", "parent"]
    assert run_argv(cli, whole) == 0
    digest = json.loads((other / "parent" / "run_manifest.json").read_text())["digest"]
    assert m["digest"] == digest


def test_a_fork_with_another_config_records_it_and_reaggregates_every_target(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """7c v2.1: a fork may run a later scenario file (same scenario id). Its manifest records its
    own config and commit, the parent's stay in ``forked_from``, and every target is
    re-aggregated at the fork point under the new config."""
    runs = tmp_path / "runs"
    assert run_argv(cli, ["--scenario", SCENARIO, "--runs-dir", str(runs), *PARENT,
                          "--run-id", "parent"]) == 0  # fmt: skip
    later = tmp_path / "later.yaml"
    text = (REPO / SCENARIO).read_text(encoding="utf-8")
    later.write_text(
        text.replace("  horizon_days: 1\n", "  horizon_days: 1\n  commit_to_views: true\n", 1)
    )
    assert later.read_text() != text
    parent = json.loads((runs / "parent" / "run_manifest.json").read_text())
    fork = ["--scenario", str(later), "--runs-dir", str(runs), "--end", "2026-11-03T04:00:00Z",
            "--from-run", "parent", "--run-id", "fork"]  # fmt: skip
    assert run_argv(cli, fork) == 0
    m = json.loads((runs / "fork" / "run_manifest.json").read_text())
    f = m["forked_from"]
    assert f["parent_config_hash"] == parent["config_hash"] != m["config_hash"]
    assert f["parent_scenario_path"] == parent["scenario_path"]
    assert m["scenario_path"] == str(later)
    assert f["reaggregated"]["at"] == f["clock_time"] == "2026-11-03T00:00:00Z"
    assert isinstance(f["reaggregated"]["forecasts_changed"], int)


def test_a_fork_caps_its_own_calls(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = ["--scenario", SCENARIO, "--runs-dir", str(tmp_path)]
    assert run_argv(cli, [*base, *PARENT, "--run-id", "parent"]) == 0
    used = json.loads((tmp_path / "parent" / "run_manifest.json").read_text())
    capsys.readouterr()
    fork = [*base, "--end", "2026-11-03T04:00:00Z", "--from-run", "parent", "--run-id", "fork"]
    assert run_argv(cli, [*fork, "--max-llm-calls", "5"]) == 0
    m = json.loads((tmp_path / "fork" / "run_manifest.json").read_text())
    parent_calls = m["forked_from"]["llm_calls"]
    assert m["budget"]["max_llm_calls_per_run"] == used["budget"]["max_llm_calls_per_run"]
    out = capsys.readouterr().out
    assert f"calls of {parent_calls + 5}" in out


def test_fork_usage_errors(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = ["--scenario", SCENARIO, "--runs-dir", str(tmp_path)]
    with pytest.raises(SystemExit) as exc:
        run_argv(cli, [*base, "--end", "2026-11-03T04:00:00Z", "--from-run", "nope"])
    assert exc.value.code == 2 and "no run_manifest.json" in capsys.readouterr().err
    assert run_argv(cli, [*base, *PARENT, "--run-id", "parent"]) == 0
    with pytest.raises(SystemExit) as exc:  # the fork must end after the checkpoint
        run_argv(cli, [*base, "--end", "2026-11-02T23:00:00Z", "--from-run", "parent"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        run_argv(cli, [*base, "--end", "2026-11-03T04:00:00Z"])  # no --start for a new run
    assert exc.value.code == 2 and "--start is required" in capsys.readouterr().err


def test_dataset_override_is_recorded_and_reused_on_resume(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import shutil

    ds = tmp_path / "ds"
    shutil.copytree(REPO / "tests" / "fixtures" / "mini_dataset", ds)
    base = ["--scenario", SCENARIO, "--runs-dir", str(tmp_path / "runs")]
    assert run_argv(cli, [*base, *WINDOW, "--run-id", "r", "--dataset", str(ds)]) == 0
    m = json.loads((tmp_path / "runs" / "r" / "run_manifest.json").read_text())
    assert m["dataset_path"] == str(ds)
    # a resume reads the recorded dataset; another dataset is refused
    assert run_argv(cli, [*base, "--end", WINDOW[3], "--resume", "r"]) == 0
    other = tmp_path / "other"
    shutil.copytree(ds, other)
    mf = json.loads((other / "manifest.json").read_text())
    (other / "manifest.json").write_text(json.dumps(mf | {"coverage_end": "2026-11-04T22:00:00Z"}))
    with pytest.raises(SystemExit) as exc:
        run_argv(cli, [*base, "--end", WINDOW[3], "--resume", "r", "--dataset", str(other)])
    assert exc.value.code == 2 and "dataset differs" in capsys.readouterr().err


def test_stop_on_budget_exits_3_and_names_the_cap(
    cli: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The opening pass alone uses more than 5 calls: the run stops before its first event.
    code = run(cli, tmp_path, "--run-id", "capped", "--max-llm-calls", "5", "--stop-on-budget")
    assert code == 3
    captured = capsys.readouterr()
    assert "run id: capped" in captured.out
    assert "max_llm_calls_per_run reached" in captured.err and "no day checkpoint" in captured.err
    m = json.loads((tmp_path / "capped" / "run_manifest.json").read_text())
    assert m["finished"] is False
