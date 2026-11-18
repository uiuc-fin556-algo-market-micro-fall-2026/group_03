"""Runs made by an older version: a clear 409 with ``code: old_run``, never a 500 (session 5d).

Three kinds of old run, each a copy of the scripted ``api_test`` run: a store without a table
added later (``verifications``, phase 4), a run whose dataset is no longer available, and a run
whose scenario file is gone.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from api_run import LOCAL, SCENARIO_ID
from conftest import open_data
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.api.runs import OLD_RUN

ROUTES = ["", "/forecasts", "/matrix", "/drivers", "/claims", "/changelog", "/activity"]


def _copy(runs_root: Path, dest: Path) -> Path:
    shutil.copytree(runs_root / "api_test", dest / "api_test")
    return dest / "api_test"


def _client(root: Path, *, with_data: bool = True) -> Iterator[TestClient]:
    app = create_app(root, open_data if with_data else None)
    with TestClient(app, base_url=LOCAL, raise_server_exceptions=False) as c:
        yield c
    app.state.registry.close()


@pytest.fixture
def no_verifications(runs_root: Path, tmp_path: Path) -> Iterator[TestClient]:
    run = _copy(runs_root, tmp_path)
    with sqlite3.connect(run / "store.sqlite") as db:
        db.execute("DROP TABLE verifications")
    yield from _client(tmp_path)


def test_a_store_without_a_newer_table_is_an_old_run(no_verifications: TestClient) -> None:
    statuses = {}
    for path in ROUTES:
        r = no_verifications.get(f"/scenarios/{SCENARIO_ID}{path}")
        statuses[path] = r.status_code
        assert r.status_code != 500, (path, r.text)
        if r.status_code == 409:
            body = r.json()
            assert body["code"] == OLD_RUN
            assert "older version" in body["detail"]
            assert "verifications table" in body["detail"]
    # the routes that read verifications say so; the rest still work
    assert statuses["/claims"] == 409 and statuses["/activity"] == 409
    assert statuses["/forecasts"] == 200


def test_a_missing_dataset_is_an_old_run(runs_root: Path, tmp_path: Path) -> None:
    _copy(runs_root, tmp_path)
    for c in _client(tmp_path, with_data=False):
        r = c.get(f"/scenarios/{SCENARIO_ID}/drivers")
        assert r.status_code == 409
        assert r.json()["code"] == OLD_RUN
        assert "dataset" in r.json()["detail"]


def test_a_missing_scenario_file_is_an_old_run(runs_root: Path, tmp_path: Path) -> None:
    run = _copy(runs_root, tmp_path)
    manifest = json.loads((run / "run_manifest.json").read_text(encoding="utf-8"))
    manifest["scenario_path"] = str(tmp_path / "gone.yaml")
    (run / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for c in _client(tmp_path):
        r = c.get(f"/scenarios/{SCENARIO_ID}/matrix")
        assert r.status_code == 409
        assert r.json()["code"] == OLD_RUN
        assert "scenario file" in r.json()["detail"]


def test_ordinary_errors_carry_no_code(client: TestClient) -> None:
    r = client.get(f"/scenarios/{SCENARIO_ID}/targets/NOPE/graph")
    assert r.status_code == 404
    assert "code" not in r.json()
