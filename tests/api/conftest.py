"""Fixtures of the API tests: a runs folder with two scripted replays of ``scn_mini_api``.

``api_test`` is the full replay (see ``api_run.py``); ``api_short`` is the same scenario stopped
early, so the scenario has two runs. The FastAPI app is built over that folder, with the file-store
adapter on the committed mini fixture as its data source (tests only: harness/api imports no
adapter). ``store`` opens the full run's store for the tests' own expectations.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from api_run import LOCAL, ROOT, SCENARIO_ID, api_replay
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import DataSource
from harness.store import RunStore

SHORT_END = datetime(2026, 11, 3, 12, tzinfo=UTC)


def _build(root: Path) -> None:
    api_replay(root / "api_test")
    api_replay(root / "api_short", end=SHORT_END)


@pytest.fixture(scope="session")
def runs_root(tmp_path_factory: pytest.TempPathFactory, worker_id: str) -> Path:
    """Built once per test session; xdist workers share it (atomic mkdir as the lock)."""
    if worker_id == "master":
        root = tmp_path_factory.mktemp("runs")
        _build(root)
        return root
    shared = tmp_path_factory.getbasetemp().parent / "api_runs"
    done = shared / ".done"
    try:
        shared.mkdir()
    except FileExistsError:
        deadline = time.monotonic() + 600
        while not done.exists():
            if (shared / ".failed").exists():
                raise RuntimeError("the worker building the API runs failed") from None
            if time.monotonic() > deadline:
                raise TimeoutError("another worker did not finish building the API runs") from None
            time.sleep(0.2)
        return shared
    try:
        _build(shared)
    except BaseException:
        (shared / ".failed").touch()
        raise
    done.touch()
    return shared


def open_data(dataset: Path) -> DataSource:
    return FileStoreAdapter(dataset if dataset.is_absolute() else ROOT / dataset)


@pytest.fixture(scope="session")
def client(runs_root: Path) -> Iterator[TestClient]:
    app = create_app(runs_root, open_data)
    with TestClient(app, base_url=LOCAL) as c:
        yield c
    app.state.registry.close()


@pytest.fixture(scope="session")
def store(runs_root: Path) -> Iterator[RunStore]:
    with RunStore.open(runs_root / "api_test" / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        yield s
