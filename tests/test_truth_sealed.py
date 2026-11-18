"""CLAUDE.md rule 3: synthetic ground truth is readable only by the generator, scoring and tests.

No harness package other than ``harness/synthetic`` (the generator) and ``harness/eval`` (the
scoring code, phase 4e) may name the truth folder or import the truth module. Inside
``harness/eval``, only ``truth_access.py`` may import the truth module, and no harness package
outside ``harness/eval`` may import ``harness.eval`` (so nothing the system runs can reach the
scorer's view of the truth).
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVAL = REPO / "harness" / "eval"
ALLOWED = {REPO / "harness" / "synthetic", EVAL}
PATTERN = re.compile(r"truth", re.IGNORECASE)
TRUTH_IMPORT = re.compile(
    r"^\s*(from|import)\s+harness\.synthetic(\.truth|\s+import\s+.*\btruth\b)"
)
EVAL_IMPORT = re.compile(r"^\s*(from|import)\s+harness\.eval\b")


def _lines(path: Path) -> list[tuple[int, str]]:
    return list(enumerate(path.read_text().splitlines(), start=1))


def test_only_the_generator_and_the_scorer_refer_to_truth() -> None:
    offenders = []
    for path in sorted((REPO / "harness").rglob("*.py")):
        if any(path.is_relative_to(a) for a in ALLOWED):
            continue
        for lineno, line in _lines(path):
            if PATTERN.search(line):
                offenders.append(f"{path.relative_to(REPO)}:{lineno}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


def test_only_truth_access_imports_the_truth_module() -> None:
    offenders = []
    for path in sorted(EVAL.rglob("*.py")):
        if path.name == "truth_access.py":
            continue
        for lineno, line in _lines(path):
            if TRUTH_IMPORT.search(line) or "read_truth" in line or "TRUTH_DIR" in line:
                offenders.append(f"{path.relative_to(REPO)}:{lineno}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


def test_truth_access_exists_and_reads_truth() -> None:
    text = (EVAL / "truth_access.py").read_text()
    assert "harness.synthetic.truth" in text


def test_nothing_outside_eval_imports_the_scorer() -> None:
    offenders = []
    for path in sorted((REPO / "harness").rglob("*.py")):
        if path.is_relative_to(EVAL):
            continue
        for lineno, line in _lines(path):
            if EVAL_IMPORT.search(line):
                offenders.append(f"{path.relative_to(REPO)}:{lineno}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
