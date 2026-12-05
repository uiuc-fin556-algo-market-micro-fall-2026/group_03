"""scripts/eval_recorded.py: the error path (the evaluation itself is in tests/eval)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import eval_recorded  # noqa: E402


def test_a_missing_run_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    code = eval_recorded.main(
        [
            "--llm-run",
            "a",
            "--baseline-run",
            "b",
            "--runs-dir",
            str(tmp_path),
            "--targets",
            str(tmp_path / "t.yaml"),
        ]
    )
    assert code == 2
    assert "error:" in capsys.readouterr().err


def test_baseline_and_compare_runs_exclude_each_other(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        eval_recorded.main(["--llm-run", "a", "--baseline-run", "b", "--compare-run", "c"])


def test_a_compared_run_gets_labels_and_keeps_its_own_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: dict[str, object] = {}
    summary = {"coverage_80": {"hits": 0, "n": 0}, "coverage_95": {"hits": 0, "n": 0}}

    def fake_evaluate(llm: Path, base: Path, targets: Path, **kw: object) -> dict[str, object]:
        seen.update(kw, llm=llm, base=base)
        both = {"llm": {**summary, "status": {}}, "rule": {**summary, "status": {}}}
        return {"comparison": {"primary_1d": both, "all_1d": both}}

    def fake_write(dirs: list[Path], result: object, notes: object) -> None:
        seen["dirs"] = dirs

    monkeypatch.setattr(eval_recorded, "evaluate", fake_evaluate)
    monkeypatch.setattr(eval_recorded, "write_eval", fake_write)
    argv = ["--llm-run", "new", "--runs-dir", str(tmp_path), "--targets", "t.yaml"]
    code = eval_recorded.main(
        [
            *argv,
            "--compare-run",
            "old",
            "--llm-state-at",
            "2026-10-20T01:00:00Z",
            "--llm-label",
            "v2.1",
            "--compare-label",
            "v1",
        ]
    )
    assert code == 0
    assert seen["dirs"] == [tmp_path / "new"]  # only the first run's folder is written
    assert str(seen["llm_state_at"]) == "2026-10-20 01:00:00+00:00"
    labels = seen["labels"]
    assert isinstance(labels, dict) and labels["rule_short"] == "v1"
    assert eval_recorded.main([*argv, "--baseline-run", "old"]) == 0
    assert seen["dirs"] == [tmp_path / "new", tmp_path / "old"] and seen["labels"] is None
    assert seen["llm_state_at"] is None


def test_also_run_and_changes_from_are_passed_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}
    summary = {"coverage_80": {"hits": 0, "n": 0}, "coverage_95": {"hits": 0, "n": 0}}

    def fake_evaluate(llm: Path, base: Path, targets: Path, **kw: object) -> dict[str, object]:
        seen.update(kw)
        both = {"llm": {**summary, "status": {}}, "rule": {**summary, "status": {}}}
        return {"comparison": {"primary_1d": both, "all_1d": both}}

    monkeypatch.setattr(eval_recorded, "evaluate", fake_evaluate)
    monkeypatch.setattr(eval_recorded, "write_eval", lambda d, r, n: seen.update(dirs=d))
    base = ["--llm-run", "new", "--compare-run", "old", "--runs-dir", str(tmp_path)]
    code = eval_recorded.main(
        [
            *base,
            "--targets",
            "t.yaml",
            "--also-run",
            "mid,v2.1,2026-10-20T01:00:00Z",
            "--changes-from",
            "2026-10-20T01:00:00Z",
        ]
    )
    assert code == 0 and seen["dirs"] == [tmp_path / "new"]
    [(key, path, at)] = seen["extra_runs"]  # type: ignore[misc]
    assert key == "also_1" and path == tmp_path / "mid" and str(at) == "2026-10-20 01:00:00+00:00"
    labels = seen["labels"]
    assert isinstance(labels, dict) and labels["also_1_short"] == "v2.1"
    assert str(seen["changes_from"]) == "2026-10-20 01:00:00+00:00"
    assert eval_recorded.main([*base, "--targets", "t.yaml", "--also-run", "mid"]) == 2


def test_sealed_results_and_split_from_are_passed_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}
    summary = {"coverage_80": {"hits": 0, "n": 0}, "coverage_95": {"hits": 0, "n": 0}}

    def fake_evaluate(llm: Path, base: Path, targets: Path, **kw: object) -> dict[str, object]:
        seen.update(kw)
        both = {"llm": {**summary, "status": {}}, "rule": {**summary, "status": {}}}
        return {"comparison": {"primary_1d": both, "all_1d": both}}

    def fake_sealed(name: str, contracts: Path) -> dict[str, bool]:
        seen.update(sealed=(name, contracts))
        return {"GOV_XX": True}

    monkeypatch.setattr(eval_recorded, "evaluate", fake_evaluate)
    monkeypatch.setattr(eval_recorded, "sealed_outcomes", fake_sealed)
    monkeypatch.setattr(eval_recorded, "write_eval", lambda d, r, n: None)
    (tmp_path / "new").mkdir()
    (tmp_path / "new" / "run_manifest.json").write_text('{"scenario_path": "scenarios/x.yaml"}')
    base = ["--llm-run", "new", "--compare-run", "old", "--runs-dir", str(tmp_path)]
    code = eval_recorded.main(
        [*base, "--sealed-results", "r.json", "--split-from", "2026-10-20T01:00:00Z"]
    )
    assert code == 0
    assert seen["sealed"] == ("r.json", Path("scenarios/x.contracts.yaml"))
    assert seen["outcomes"] == {"GOV_XX": True}
    assert str(seen["split_from"]) == "2026-10-20 01:00:00+00:00"
    code = eval_recorded.main(
        [*base, "--targets", "t.yaml", "--sealed-results", "r.json", "--contracts", "c.yaml"]
    )
    assert code == 0 and seen["sealed"] == ("r.json", Path("c.yaml"))
    assert seen["split_from"] is None
