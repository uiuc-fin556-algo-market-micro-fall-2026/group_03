"""GET /runs/{id}/stream, the live feed (phase-5.md §5b): Server-Sent Events in replay-clock
order, resumable with Last-Event-ID, ending once the run is over."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from api_run import LOCAL, ROOT, SCENARIO_ID, START
from fastapi.testclient import TestClient
from spawn_worker import SpawnLauncher

from harness.api.app import create_app
from harness.core.models import Event, Forecast
from harness.store import RunStore
from harness.store.control import ControlStore

SCENARIOS = ROOT / "tests" / "fixtures" / "scenarios"


def parse(text: str) -> list[dict[str, Any]]:
    out = []
    for block in text.split("\n\n"):
        msg: dict[str, Any] = {}
        data = []
        for line in block.splitlines():
            if line.startswith(":"):
                continue
            field, _, value = line.partition(": ")
            if field == "data":
                data.append(value)
            elif field in ("id", "event"):
                msg[field] = value
        if msg:
            msg["data"] = json.loads("\n".join(data))
            out.append(msg)
    return out


def read(c: TestClient, url: str, **headers: str) -> list[dict[str, Any]]:
    with c.stream("GET", url, headers=headers) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        return parse("".join(r.iter_text()))


def test_a_finished_run_streams_everything_then_ends(runs_root: Path, store: RunStore) -> None:
    app = create_app(runs_root, stream_poll=0.01)
    with TestClient(app, base_url=LOCAL) as c:
        msgs = read(c, "/runs/api_test/stream")
    assert msgs[-1]["event"] == "end" and msgs[-1]["data"]["state"] == "finished"
    kinds = [m["event"] for m in msgs]
    n_fct = len(store.db.read("SELECT 1 FROM forecasts"))
    assert kinds.count("forecast") == n_fct
    assert kinds.count("event") == len(store.db.read("SELECT 1 FROM events"))
    assert kinds.count("changelog") == len(store.logs.changelog())
    assert kinds.count("llm_call") == len(store.logs.llm_calls())
    assert {"directive", "review", "tool_call"} <= set(kinds)
    times = [m["data"]["created_at"] for m in msgs if "created_at" in m["data"]]
    assert times == sorted(times)  # replay-clock order
    for m in msgs:
        if m["event"] == "forecast" and m["data"]["status"] != "estimated":
            assert "mean" not in m["data"]  # null is a result, here too
        if m["event"] == "llm_call":
            assert set(m["data"]) <= {
                "created_at", "role", "agent_id", "backend", "model", "ok", "error",
                "latency_ms", "tokens_in", "tokens_out", "event_id",
            }  # fmt: skip
    app.state.registry.close()


def test_last_event_id_resumes_without_gaps_or_repeats(runs_root: Path) -> None:
    app = create_app(runs_root, stream_poll=0.01)
    with TestClient(app, base_url=LOCAL) as c:
        full = read(c, "/runs/api_test/stream")
        for k in (0, 7, len(full) // 2, len(full) - 3):
            rest = read(c, "/runs/api_test/stream", **{"last-event-id": full[k]["id"]})
            want = [(m["event"], m["data"]) for m in full[k + 1 :]]
            assert [(m["event"], m["data"]) for m in rest] == want, k
        assert read(c, f"/runs/api_test/stream?cursor={full[3]['id']}")[0] == full[4]
    app.state.registry.close()


def test_a_bad_cursor_or_run_is_refused(runs_root: Path) -> None:
    app = create_app(runs_root, stream_poll=0.01)
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get("/runs/api_test/stream", headers={"last-event-id": "x9"}).status_code == 422
        assert c.get("/runs/api_test/stream?cursor=f-1").status_code == 422
        assert c.get("/runs/nope/stream").status_code == 404
    app.state.registry.close()


WAIT = 300.0  # generous: other sessions may load the machine; every wait is on a condition


def wait_until(cond: Callable[[], bool], what: str, timeout: float = WAIT) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {timeout:.0f}s waiting for {what}")
        time.sleep(0.05)


def test_a_live_run_streams_as_it_is_stepped(tmp_path: Path) -> None:
    """Start paused, one step, resume to the end; the stream must report every state transition
    (paused included), every forecast version and event, then end. No fixed sleeps."""
    launcher = SpawnLauncher()
    app = create_app(tmp_path, launcher=launcher, scenario_roots=[SCENARIOS], stream_poll=0.02)
    end = datetime(2026, 11, 3, 10, tzinfo=UTC)
    body = {
        "scenario": "mini_api.yaml",
        "start": START.isoformat(),
        "end": end.isoformat(),
        "speed": 0,
        "max_llm_calls": 100,
        "max_tokens": 500_000,
        "run_id": "live1",
        "start_paused": True,
    }
    got: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def consume(c: TestClient) -> None:
        try:
            got.extend(read(c, "/runs/live1/stream"))
        except BaseException as exc:  # surfaced below, not lost in the thread
            errors.append(exc)

    with TestClient(app, base_url=LOCAL) as c:
        assert c.post("/runs", json=body).status_code == 201
        t = threading.Thread(target=consume, args=(c,), daemon=True)
        t.start()
        control = ControlStore(tmp_path / "live1" / "control.sqlite")
        try:

            def state() -> tuple[str | None, int]:
                st = control.status()
                return (st.state, st.steps_done) if st else (None, 0)

            wait_until(lambda: state() == ("paused", 0), "the worker to start paused")
            control.add_command("step")
            wait_until(lambda: state() == ("paused", 1), "one step, then paused again")
            control.add_command("resume")
            wait_until(lambda: state()[0] == "finished", "the run to finish")
        finally:
            control.close()
        t.join(WAIT)
        assert not t.is_alive(), "the stream did not end after the run finished"
    launcher.join(WAIT)
    assert not errors, errors
    states = [m["data"]["state"] for m in got if m["event"] == "status"]
    assert "paused" in states and "running" in states and states[-1] == "finished", states
    assert got[-1]["event"] == "end" and got[-1]["data"]["state"] == "finished"
    with RunStore.open(tmp_path / "live1" / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        n_fct = len(s.db.read("SELECT 1 FROM forecasts"))
        n_evt = len(s.objects.query(Event))
        last = max((v.created_at for v in s.objects.query(Forecast)), default=None)
    assert sum(m["event"] == "forecast" for m in got) == n_fct > 0
    assert sum(m["event"] == "event" for m in got) == n_evt
    assert last is not None and last <= end
    app.state.registry.close()


def test_status_messages_report_every_transition() -> None:
    """Unit check of the fix: a short "paused" between two polls is still reported."""
    from harness.api.control import RunStatusOut
    from harness.api.stream import Cursor, status_messages
    from harness.store.control import Status

    t = datetime(2026, 11, 18, tzinfo=UTC)
    rows = [
        Status(state=st, steps_done=n, created_at=t)
        for st, n in [("starting", 0), ("paused", 0), ("paused", 0), ("running", 1), ("paused", 1),
                      ("running", 1), ("running", 2), ("finished", 3)]
    ]  # fmt: skip
    current = RunStatusOut(run_id="r", controlled=True, state="finished", steps_done=3)
    cur = Cursor.decode(None)
    msgs, last = status_messages(rows[:3], current, cur, None)
    assert [json.loads(m.data)["state"] for m in msgs] == ["starting", "paused"]
    msgs, last = status_messages(rows, current, cur, last)
    assert [json.loads(m.data)["state"] for m in msgs] == [
        "running",
        "paused",
        "running",
        "finished",
    ]
    assert cur["s"] == len(rows) and last == "finished"
    assert status_messages(rows, current, cur, last)[0] == []  # nothing new
