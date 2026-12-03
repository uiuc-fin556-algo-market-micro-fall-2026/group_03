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
