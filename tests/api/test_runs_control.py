"""Replay control through the API (phase-5.md §5b "Tests"): start -> pause -> step -> resume ->
stop on a short rule-orchestrator replay in a real worker process; an API restart; invalid moves
(409) and bad requests (422)."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from api_run import LOCAL, ROOT, START
from fastapi import FastAPI
from fastapi.testclient import TestClient
from spawn_worker import NoLauncher, SpawnLauncher

from harness.api.app import create_app
from harness.api.control import NOTES

SCENARIOS = ROOT / "tests" / "fixtures" / "scenarios"
END = datetime(2026, 11, 3, 14, tzinfo=UTC)
JSON = {"content-type": "application/json"}


def body(**kw: Any) -> dict[str, Any]:
    return {
        "scenario": "mini_api.yaml",
        "start": START.isoformat(),
        "end": END.isoformat(),
        "speed": 0,
        "max_llm_calls": 100,
        "max_tokens": 500_000,
    } | kw


def make(root: Path, launcher: Any, **kw: Any) -> FastAPI:
    return create_app(root, launcher=launcher, scenario_roots=[SCENARIOS], **kw)


@pytest.fixture
def spawn() -> Iterator[SpawnLauncher]:
    launcher = SpawnLauncher()
    yield launcher
    launcher.join()


def wait_for(
    get: Callable[[], dict[str, Any]], cond: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    deadline = time.monotonic() + 120
    while True:
        st = get()
        if cond(st):
            return st
        assert time.monotonic() < deadline, f"timed out; last status {st}"
        time.sleep(0.05)


def cmd(c: TestClient, run_id: str, kind: str) -> Any:
    if kind == "stop":
        return c.request("DELETE", f"/runs/{run_id}", headers=JSON)
    return c.post(f"/runs/{run_id}/{kind}", json={})


def test_start_pause_step_resume_stop(tmp_path: Path, spawn: SpawnLauncher) -> None:
    app = make(tmp_path, spawn)
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", json=body(run_id="ctl1", speed=1.0))  # one step per second
        assert r.status_code == 201, r.text
        assert r.json()["notes"] == list(NOTES)
        get = lambda: c.get("/runs/ctl1").json()  # noqa: E731
        wait_for(get, lambda s: s["state"] == "running" and s["steps_done"] >= 1)
        assert cmd(c, "ctl1", "pause").status_code == 200
        st = wait_for(get, lambda s: s["state"] == "paused")
        n = st["steps_done"]
        assert st["allowed"] == ["resume", "step", "stop"]
        time.sleep(1.5)
        assert get()["steps_done"] == n  # paused: no step runs
        assert cmd(c, "ctl1", "step").status_code == 200
        st = wait_for(get, lambda s: s["steps_done"] == n + 1 and s["state"] == "paused")
        assert cmd(c, "ctl1", "resume").status_code == 200
        wait_for(get, lambda s: s["state"] == "running")
        assert cmd(c, "ctl1", "stop").status_code == 200
        st = wait_for(get, lambda s: s["state"] == "stopped")
        assert st["allowed"] == [] and st["steps_done"] < 8
        assert [x["kind"] for x in st["commands"]] == ["pause", "step", "resume", "stop"]
        assert cmd(c, "ctl1", "resume").status_code == 409  # stop is final
        # the stopped run is readable like any other
        r = c.get("/scenarios/scn_mini_api/forecasts", params={"run": "ctl1"})
        assert r.status_code == 200 and r.json()["forecasts"]


def test_an_api_restart_does_not_stop_the_run(tmp_path: Path, spawn: SpawnLauncher) -> None:
    first = make(tmp_path, spawn)
    with TestClient(first, base_url=LOCAL) as c:
        assert c.post("/runs", json=body(run_id="ctl2", start_paused=True)).status_code == 201
        wait_for(lambda: c.get("/runs/ctl2").json(), lambda s: s["state"] == "paused")
    first.state.registry.close()
    second = make(tmp_path, SpawnLauncher())  # a new API: it never launched this worker
    with TestClient(second, base_url=LOCAL) as c:
        st = c.get("/runs/ctl2").json()
        assert st["alive"] is True and st["state"] == "paused"
        assert cmd(c, "ctl2", "resume").status_code == 200
        st = wait_for(lambda: c.get("/runs/ctl2").json(), lambda s: s["state"] == "finished")
        assert st["steps_done"] == 8 and st["clock"].startswith("2026-11-03T14:00")


def test_invalid_moves_are_409(tmp_path: Path, spawn: SpawnLauncher) -> None:
    app = make(tmp_path, spawn)
    with TestClient(app, base_url=LOCAL) as c:
        assert c.post("/runs", json=body(run_id="ctl3", start_paused=True)).status_code == 201
        wait_for(lambda: c.get("/runs/ctl3").json(), lambda s: s["state"] == "paused")
        assert cmd(c, "ctl3", "pause").status_code == 409
        assert c.post("/runs", json=body(run_id="ctl3")).status_code == 409  # id taken
        assert cmd(c, "ctl3", "resume").status_code == 200
        wait_for(lambda: c.get("/runs/ctl3").json(), lambda s: s["state"] == "finished")
        for kind in ("pause", "step", "resume", "stop"):
            r = cmd(c, "ctl3", kind)
            assert r.status_code == 409 and "finished" in r.json()["detail"]
        assert cmd(c, "nope", "pause").status_code == 404


def test_a_lost_worker_can_be_stopped_or_resumed(tmp_path: Path) -> None:
    dead = NoLauncher()
    app = make(tmp_path, dead)
    with TestClient(app, base_url=LOCAL) as c:
        assert c.post("/runs", json=body(run_id="ctl4")).status_code == 201
        st = c.get("/runs/ctl4").json()
        assert st["state"] == "lost" and st["alive"] is False
        assert st["allowed"] == ["resume", "stop"]
        assert cmd(c, "ctl4", "step").status_code == 409
        r = cmd(c, "ctl4", "resume")  # no checkpoint yet: can't be recovered
        assert r.status_code == 409 and "checkpoint" in r.json()["detail"]
        assert cmd(c, "ctl4", "stop").json()["state"] == "stopped"


def test_runs_lists_api_and_cli_runs(tmp_path: Path, runs_root: Path) -> None:
    app = make(runs_root, NoLauncher())
    with TestClient(app, base_url=LOCAL) as c:
        runs = {r["run_id"]: r for r in c.get("/runs").json()["runs"]}
        assert runs["api_test"]["controlled"] is False and runs["api_test"]["state"] == "finished"
        assert cmd(c, "api_test", "pause").status_code == 409


@pytest.mark.parametrize(
    "bad",
    [
        {"max_llm_calls": None},
        {"max_tokens": None},
        {"max_llm_calls": 0},
        {"start": "2026-11-03T06:00:00"},  # naive
        {"end": START.isoformat()},  # end not after start
        {"run_id": "../escape"},
        {"run_id": "a/b"},
        {"run_id": "x" * 65},
        {"scenario": "../scenarios/mini_api.yaml"},
        {"scenario": str(SCENARIOS / "mini_api.yaml")},  # absolute path
        {"scenario": "nope.yaml"},
        {"scenario": "../../../../etc/passwd"},
        {"scenario": ".hidden.yaml"},
        {"scenario": "mini_api.yaml/../mini_api.yaml"},
        {"orchestrator": "magic"},
        {"step_seconds": 1},
        {"surprise": True},
    ],
)
def test_bad_requests_are_422(tmp_path: Path, bad: dict[str, Any]) -> None:
    launcher = NoLauncher()
    app = make(tmp_path, launcher)
    req = {k: v for k, v in (body() | bad).items() if v is not None}
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", json=req)
    assert r.status_code == 422, r.text
    assert launcher.launched == [] and not any(tmp_path.iterdir())


def test_bad_run_ids_in_the_path_are_422(tmp_path: Path) -> None:
    app = make(tmp_path, NoLauncher())
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get("/runs/bad.id").status_code == 422
        assert c.post("/runs/bad%2Fid/pause", json={}).status_code in (404, 422)


def test_refuses_to_start_with_anthropic_api_key_set(tmp_path: Path) -> None:
    launcher = NoLauncher()
    app = make(tmp_path, launcher, env={"ANTHROPIC_API_KEY": "sentinel-value-for-the-test"})
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", json=body())
    assert r.status_code == 409 and "ANTHROPIC_API_KEY" in r.json()["detail"]
    assert "sentinel-value-for-the-test" not in r.text and launcher.launched == []
