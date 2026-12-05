"""The only code that reads ``data/eval_only/`` (7c v3): results kept out of every dataset.

Some real outcomes (the state-race results) are delivered separately from the raw data, for
scoring only. They are never an input of the builder, so no dataset, adapter, tool or agent can
see them. This module is the evaluation's one access path to them: other modules in
``harness/eval`` receive the content from here, and nothing outside ``harness/eval`` may import
the evaluation (``tests/test_eval_only_sealed.py`` enforces both). The content is returned as
it is; the scorer interprets it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EVAL_ONLY_DIR = Path("data") / "eval_only"


class EvalOnlyError(RuntimeError):
    pass


def read_eval_only(name: str, *, root: Path = Path(".")) -> Any:
    """The JSON file ``name`` of ``<root>/data/eval_only/`` (a bare file name)."""
    if not name or Path(name).name != name or name.startswith("."):
        raise EvalOnlyError(f"{name!r} is not a bare file name")
    path = Path(root) / EVAL_ONLY_DIR / name
    if not path.is_file():
        raise EvalOnlyError(f"{path}: no such file")
    return json.loads(path.read_text(encoding="utf-8"))
