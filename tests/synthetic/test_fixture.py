r"""The committed fixture ``tests/fixtures/mini_dataset/`` is exactly the ``mini`` config's output.

If this fails after an intended change to the generator or the ``mini`` config, regenerate it:

    uv run python scripts/generate_synthetic.py \
        --config mini --out tests/fixtures/mini_dataset --overwrite
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from harness.data.schema import TABLE_PATHS

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "mini_dataset"
MAX_FIXTURE_BYTES = 500 * 1024  # phase-1.md §1b


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_fixture_matches_the_generator(mini_generated: Path) -> None:
    committed = _hashes(FIXTURE)
    assert committed == _hashes(mini_generated), (
        "tests/fixtures/mini_dataset is stale; regenerate it (see this module's docstring)"
    )
    assert set(TABLE_PATHS.values()) | {"manifest.json", "truth/truth.json"} <= set(committed)


def test_fixture_is_small() -> None:
    total = sum(p.stat().st_size for p in FIXTURE.rglob("*") if p.is_file())
    assert total < MAX_FIXTURE_BYTES


def test_script_writes_the_fixture_and_refuses_to_clobber(tmp_path: Path) -> None:
    script = REPO / "scripts" / "generate_synthetic.py"
    out = tmp_path / "mini"

    def run(*extra: str) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(script), "--config", "mini", "--out", str(out), *extra]
        return subprocess.run(cmd, capture_output=True, text=True, cwd=REPO, check=False)

    first = run()
    assert first.returncode == 0, first.stderr
    assert _hashes(out) == _hashes(FIXTURE)
    assert run().returncode == 2  # not empty, no --overwrite
    assert run("--overwrite").returncode == 0
    assert _hashes(out) == _hashes(FIXTURE)

    not_a_dataset = tmp_path / "notes"
    not_a_dataset.mkdir()
    (not_a_dataset / "keep.txt").write_text("keep")
    cmd = [sys.executable, str(script), "--config", "mini", "--out", str(not_a_dataset)]
    refused = subprocess.run([*cmd, "--overwrite"], capture_output=True, text=True, check=False)
    assert refused.returncode == 2 and (not_a_dataset / "keep.txt").exists()


def test_script_seed_replaces_the_config_seed(tmp_path: Path) -> None:
    script = REPO / "scripts" / "generate_synthetic.py"
    out = tmp_path / "mini_s8"
    cmd = [sys.executable, str(script), "--config", "mini", "--out", str(out), "--seed", "8"]
    done = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads((out / "manifest.json").read_text())["seed"] == 8
    assert _hashes(out) != _hashes(FIXTURE)
    bad = subprocess.run([*cmd[:-1], "-1"], capture_output=True, text=True, cwd=REPO, check=False)
    assert bad.returncode == 2
