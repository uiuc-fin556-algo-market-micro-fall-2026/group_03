"""CLI tests reuse the agent and tool test helpers (scripted FakeLLM, fixture constants)."""

from __future__ import annotations

import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
for sub in ("agents", "tools"):
    if str(TESTS / sub) not in sys.path:
        sys.path.insert(0, str(TESTS / sub))
