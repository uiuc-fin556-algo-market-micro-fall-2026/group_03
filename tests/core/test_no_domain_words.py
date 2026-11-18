"""The generic harness layers hold no domain words (CLAUDE.md "Do not", phase-1 checklist)."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GENERIC_PACKAGES = ["harness/core", "harness/data", "harness/llm", "harness/api"]
# Same pattern as the acceptance-checklist grep in docs/phases/phase-1.md.
DOMAIN_WORDS = re.compile(r"election|senate|house|candidate|party", re.IGNORECASE)


def test_no_domain_words_in_generic_packages() -> None:
    hits = []
    for pkg in GENERIC_PACKAGES:
        for path in sorted((REPO_ROOT / pkg).rglob("*.py")):
            for lineno, line in enumerate(path.read_text().splitlines(), start=1):
                if DOMAIN_WORDS.search(line):
                    hits.append(f"{path.relative_to(REPO_ROOT)}:{lineno}: {line.strip()}")
    assert not hits, "domain words in generic code:\n" + "\n".join(hits)
