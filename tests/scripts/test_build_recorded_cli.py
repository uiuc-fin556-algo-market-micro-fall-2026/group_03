"""``scripts/build_recorded.py`` on the raw samples (phase 7b)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "data"))
from recorded_sample import make_root  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "build_recorded", ROOT / "scripts" / "build_recorded.py"
)
assert _spec and _spec.loader
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)


def _args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "--config",
        str(tmp_path / "config" / "build.yaml"),
        "--root",
        str(tmp_path),
        "--out",
        str(tmp_path / "out"),
        "--report",
        str(tmp_path / "report.md"),
        *extra,
    ]


def test_builds_dataset_report_and_spot_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_root(tmp_path)
    assert cli.main(_args(tmp_path)) == 0
    assert (tmp_path / "out" / "manifest.json").is_file()
    assert (tmp_path / "report.md").read_text().startswith("# Data quality report")
    assert "point-in-time spot check: ok" in capsys.readouterr().out


def test_refuses_existing_dataset_without_overwrite(tmp_path: Path) -> None:
    make_root(tmp_path)
    assert cli.main(_args(tmp_path)) == 0
    assert cli.main(_args(tmp_path)) == 2
    assert cli.main(_args(tmp_path, "--overwrite")) == 0


def test_never_deletes_a_folder_that_is_not_a_dataset(tmp_path: Path) -> None:
    make_root(tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "keep.txt").write_text("mine")
    assert cli.main(_args(tmp_path, "--overwrite")) == 2
    assert (tmp_path / "out" / "keep.txt").read_text() == "mine"


def test_bad_raw_data_is_an_error_not_a_crash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_root(tmp_path)
    contracts = tmp_path / "config" / "contracts.yaml"
    contracts.write_text(contracts.read_text().replace('resolution: "yes"', 'resolution: "no"', 1))
    assert cli.main(_args(tmp_path)) == 1
    assert "disagrees with the mapping" in capsys.readouterr().err


def test_spot_check_passes_on_a_consistent_dataset(tmp_path: Path) -> None:
    import pandas as pd

    from harness.data.schema import read_table, write_table

    make_root(tmp_path)
    assert cli.main(_args(tmp_path)) == 0
    out = tmp_path / "out"
    c = read_table(out, "contracts").to_pandas()
    c["opens_at"] = c["opens_at"] - pd.Timedelta(days=1)  # still consistent; spot check must pass
    write_table(out, "contracts", c)
    assert cli.spot_check(out) == []
