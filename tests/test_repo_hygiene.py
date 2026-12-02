"""Repo hygiene: nothing private or large may be tracked by git.

See "Privacy and git" in CLAUDE.md. These tests read only file *names*, sizes and
`.env.example`; they never open `.env` or print any value.
"""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path, PurePosixPath

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
MAX_FILE_BYTES = 500 * 1024
FORBIDDEN_DIRS = ("data", "runs", "logs", "archive")


def _tracked_files() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=REPO_ROOT,
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not inside a git checkout")
    return [p for p in out.decode().split("\0") if p]


def test_no_env_file_tracked() -> None:
    bad = [p for p in _tracked_files() if PurePosixPath(p).name == ".env"]
    assert not bad, f"secret file(s) tracked by git: {bad}"


def test_no_data_or_output_dirs_tracked() -> None:
    bad = [p for p in _tracked_files() if PurePosixPath(p).parts[0] in FORBIDDEN_DIRS]
    assert not bad, f"data/output files tracked by git: {bad}"


# Data file types that may only be committed as small synthetic fixtures under tests/fixtures/.
DATA_SUFFIXES = (
    ".db",
    ".sqlite",
    ".sqlite3",
    ".parquet",
    ".csv",
    ".tsv",
    ".jsonl",
    ".ndjson",
    ".feather",
    ".arrow",
    ".h5",
    ".hdf5",
    ".xlsx",
    ".xls",
    ".pkl",
    ".pickle",
    ".zip",
    ".gz",
    ".zst",
    ".tar",
    ".7z",
)


def test_no_data_files_outside_fixtures() -> None:
    bad = [
        p
        for p in _tracked_files()
        if PurePosixPath(p).suffix.lower() in DATA_SUFFIXES and not p.startswith("tests/fixtures/")
    ]
    assert not bad, f"data file(s) tracked outside tests/fixtures/: {bad}"


def test_no_local_files_tracked() -> None:
    bad = [p for p in _tracked_files() if fnmatch.fnmatch(PurePosixPath(p).name, "*.local.*")]
    assert not bad, f"personal *.local.* file(s) tracked by git: {bad}"


def test_no_credential_files_tracked() -> None:
    bad = [
        p
        for p in _tracked_files()
        if "credential" in PurePosixPath(p).name.lower() or p.lower().endswith(".token")
    ]
    assert not bad, f"credential-like file(s) tracked by git: {bad}"


def test_no_claude_account_files_tracked() -> None:
    # ~/.claude.json holds the account email and org id; it must never be copied into the repo.
    bad = [p for p in _tracked_files() if PurePosixPath(p).name.startswith(".claude.json")]
    assert not bad, f"Claude account file(s) tracked by git: {bad}"


def test_gitleaks_catches_claude_login_tokens(tmp_path: Path) -> None:
    """The secret scanner must catch Claude subscription tokens, not only API keys.

    Built-in gitleaks rules miss sk-ant-oat01 / sk-ant-ort01 tokens; .gitleaks.toml adds a rule.
    The fake tokens are generated here at run time, so no token-shaped string sits in this file.
    """
    import json
    import random
    import shutil
    import string

    if shutil.which("gitleaks") is None:
        pytest.skip("gitleaks not installed (it is in the dev container)")
    rng = random.Random(0)

    def fake(prefix: str) -> str:
        return prefix + "".join(rng.choice(string.ascii_letters + string.digits) for _ in range(95))

    access, refresh = fake("sk-ant-" + "oat01-"), fake("sk-ant-" + "ort01-")
    (tmp_path / "creds.json").write_text(
        json.dumps({"claudeAiOauth": {"accessToken": access, "refreshToken": refresh}})
    )
    (tmp_path / "notes.txt").write_text(f"pasted by mistake: {fake('sk-ant-' + 'oat01-')}\n")
    report = tmp_path.parent / f"{tmp_path.name}-report.json"
    proc = subprocess.run(
        [
            "gitleaks", "dir", "--no-banner", "--redact",
            "--config", str(REPO_ROOT / ".gitleaks.toml"),
            "--report-format", "json", "--report-path", str(report),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )  # fmt: skip
    findings = json.loads(report.read_text()) if report.exists() else []
    assert proc.returncode == 1, "gitleaks did not flag fake Claude login tokens"
    assert len(findings) == 3, f"expected 3 findings, got {len(findings)}"


def test_no_large_files_tracked() -> None:
    bad = [
        p
        for p in _tracked_files()
        if (REPO_ROOT / p).is_file() and (REPO_ROOT / p).stat().st_size > MAX_FILE_BYTES
    ]
    assert not bad, f"file(s) over {MAX_FILE_BYTES // 1024} KB tracked by git: {bad}"


def _env_example_assignments() -> list[tuple[int, str, str]]:
    path = REPO_ROOT / ".env.example"
    assert path.is_file(), ".env.example is missing"
    rows = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        assert sep, f".env.example line {lineno} is not KEY=VALUE"
        rows.append((lineno, key.strip().removeprefix("export ").strip(), value))
    return rows


def test_env_example_values_are_empty() -> None:
    # Only line numbers and key names are reported, never the value itself.
    bad = [f"line {n}: {key}" for n, key, value in _env_example_assignments() if value.strip()]
    assert not bad, f".env.example must have empty values only: {bad}"


def test_env_example_never_defines_anthropic_api_key() -> None:
    # ANTHROPIC_API_KEY would make Claude Code bill the API instead of the subscription.
    keys = [key for _, key, _ in _env_example_assignments()]
    assert "ANTHROPIC_API_KEY" not in keys
