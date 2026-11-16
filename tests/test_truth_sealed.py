"""CLAUDE.md rule 3: synthetic ground truth is readable only by the generator, scoring and tests.

No harness package other than ``harness/synthetic`` may name the truth folder or import the truth
module. (Phase 4's scoring package, ``harness/eval``, will be added to ``ALLOWED`` when it exists.)
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ALLOWED = {REPO / "harness" / "synthetic"}
PATTERN = re.compile(r"truth", re.IGNORECASE)


def test_only_the_generator_refers_to_truth() -> None:
    offenders = []
    for path in sorted((REPO / "harness").rglob("*.py")):
        if any(path.is_relative_to(a) for a in ALLOWED):
            continue
        for lineno, line in enumerate(path.read_text().splitlines(), start=1):
            if PATTERN.search(line):
                offenders.append(f"{path.relative_to(REPO)}:{lineno}: {line.strip()}")
    assert not offenders, "\n".join(offenders)
