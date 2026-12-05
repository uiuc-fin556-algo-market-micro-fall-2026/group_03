"""7c v3: ``data/eval_only/`` (the state-race results) is read only by the evaluation.

Static: no harness module but ``harness/eval/eval_only.py``, and no script, names the folder or
reads through the accessor outside ``harness/eval``; the build configs never take it as an input.
At run time: a FakeLLM replay of the mini fixture with ``open`` guarded never touches it.
"""

from __future__ import annotations

import builtins
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
ACCESS = REPO / "harness" / "eval" / "eval_only.py"
EVAL = REPO / "harness" / "eval"
NAMES = re.compile(r"eval_only|state_race_results", re.IGNORECASE)


def test_only_the_accessor_names_the_folder() -> None:
    offenders = []
    for root in ("harness", "scripts", "app"):
        for path in sorted((REPO / root).rglob("*")):
            if path.suffix not in (".py", ".js", ".html", ".md") or path == ACCESS:
                continue
            for n, line in enumerate(path.read_text(errors="ignore").splitlines(), start=1):
                if not NAMES.search(line):
                    continue
                # inside harness/eval the accessor's function may be imported and called
                if path.is_relative_to(EVAL) and "read_eval_only" in line and "data/" not in line:
                    continue
                offenders.append(f"{path.relative_to(REPO)}:{n}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


def test_the_accessor_reads_only_bare_names_under_the_folder(tmp_path: Path) -> None:
    from harness.eval.eval_only import EvalOnlyError, read_eval_only

    (tmp_path / "data" / "eval_only").mkdir(parents=True)
    (tmp_path / "data" / "eval_only" / "r.json").write_text(json.dumps({"a": 1}))
    assert read_eval_only("r.json", root=tmp_path) == {"a": 1}
    for bad in ("../r.json", "x/r.json", ".hidden", ""):
        with pytest.raises(EvalOnlyError):
            read_eval_only(bad, root=tmp_path)
    with pytest.raises(EvalOnlyError, match="no such file"):
        read_eval_only("missing.json", root=tmp_path)


def test_no_build_config_takes_it_as_an_input() -> None:
    from harness.data.recorded.config import load_build_config, load_contracts

    for path in sorted((REPO / "scenarios").glob("*.build.yaml")):
        cfg = load_build_config(path)
        dump = json.dumps(cfg.model_dump(mode="json"))
        assert not NAMES.search(dump), path.name
        dump = json.dumps(load_contracts(path.parent / cfg.contracts_file).model_dump(mode="json"))
        assert not NAMES.search(dump), cfg.contracts_file


def test_a_replay_never_opens_it(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    sys.path.insert(0, str(REPO / "tests" / "agents"))
    sys.path.insert(0, str(REPO / "tests" / "runtime"))
    from test_replay import replay

    touched: list[str] = []
    real_open = builtins.open

    def guarded(file: Any, *a: Any, **kw: Any) -> Any:
        if isinstance(file, str | Path) and NAMES.search(str(file)):
            touched.append(str(file))
            raise PermissionError(f"sealed: {file}")
        return real_open(file, *a, **kw)

    monkeypatch.setattr(builtins, "open", guarded)
    monkeypatch.setattr(io, "open", guarded)
    monkeypatch.chdir(REPO)
    with pytest.raises(PermissionError):  # the guard works
        open(REPO / "data" / "eval_only" / "anything.json")  # noqa: SIM115
    touched.clear()
    replay(tmp_path_factory.mktemp("sealed") / "run")
    assert touched == []
