"""Operator actions through the API (phase 5e): budget, redirect, flag and withdraw on a run
started through the API, in a real worker process; validation by code (422), runs that take no
actions (409), and the Host/Origin/JSON guards. Applied actions show in the AI reasoning view
and the changelog at their as_of."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from api_run import LOCAL, START
from fastapi.testclient import TestClient
from spawn_worker import SpawnLauncher
from test_runs_control import body, make

RUN = "op_api"
BASE = "/scenarios/scn_mini_api"


def wait(get: Callable[[], Any], cond: Callable[[Any], bool], timeout: float = 120) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        v = get()
        if cond(v):
            return v
        assert time.monotonic() < deadline, f"timed out; last {v}"
        time.sleep(0.05)


@pytest.fixture(scope="module")
def paused(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[TestClient, Path]]:
    """A run started through the API, paused before its first step (setup done at START)."""
    root = tmp_path_factory.mktemp("op")
    launcher = SpawnLauncher()
    app = make(root, launcher)
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", json=body(run_id=RUN, start_paused=True))
        assert r.status_code == 201, r.text
        wait(lambda: c.get(f"/runs/{RUN}").json(), lambda s: s["state"] == "paused")
        # "paused" is written before the setup pass ends: wait for its role instances
        wait(
            lambda: c.get(f"/runs/{RUN}/operator").json(),
            lambda s: s["accepting"] and s["instances"],
        )
        yield c, root
        c.request("DELETE", f"/runs/{RUN}", headers={"content-type": "application/json"})
    launcher.join()


def result(c: TestClient, seq: int) -> dict[str, Any]:
    return wait(
        lambda: next(x for x in c.get(f"/runs/{RUN}").json()["commands"] if x["seq"] == seq),
        lambda x: x.get("result") is not None,
    )


def last_seq(r: Any) -> int:
    assert r.status_code == 200, r.text
    return int(r.json()["commands"][-1]["seq"])


def test_the_operator_panel_state(paused: tuple[TestClient, Path]) -> None:
    c, _ = paused
    s = c.get(f"/runs/{RUN}/operator").json()
    assert s["accepting"] and s["clock"].startswith(START.isoformat()[:19])
    assert s["limits"]["per_day"]["max"] == s["per_day"]  # the scenario's value, in force
    assert s["instances"] and all("verifier" not in i["role"] for i in s["instances"])
    assert s["flags"] == []


def test_a_budget_change_is_applied_and_recorded_with_who_and_when(
    paused: tuple[TestClient, Path],
) -> None:
    c, _ = paused
    limit = c.get(f"/runs/{RUN}/operator").json()["limits"]["per_day"]
    r = c.post(f"/runs/{RUN}/budget", json={"per_day": limit["max"] // 2, "reason": "cheaper"})
    x = result(c, last_seq(r))
    assert x["result"] == "applied" and x["source"] == "user" and x["created_at"]
    assert x["action"]["per_day"] == limit["max"] // 2 and x["event_id"].startswith("evt_op")
    assert c.get(f"/runs/{RUN}/operator").json()["per_day"] == limit["max"] // 2
    # restoring up to the scenario's value is allowed; past it is not
    too_high = c.post(f"/runs/{RUN}/budget", json={"per_day": limit["max"] + 1, "reason": "x"})
    assert too_high.status_code == 422 and "scenario's limit" in too_high.json()["detail"]
    low = c.post(f"/runs/{RUN}/budget", json={"per_day": limit["min"] - 1, "reason": "x"})
    assert low.status_code == 422 and "per-event cap" in low.json()["detail"]
    back = c.post(f"/runs/{RUN}/budget", json={"per_day": limit["max"], "reason": "restore"})
    assert result(c, last_seq(back))["result"] == "applied"


def test_a_redirect_goes_through_the_executor_as_a_user_directive(
    paused: tuple[TestClient, Path],
) -> None:
    c, _ = paused
    inst = c.get(f"/runs/{RUN}/operator").json()["instances"][0]["instance_id"]
    r = c.post(
        f"/runs/{RUN}/redirect",
        json={"instance_id": inst, "instructions": "only look at permits", "reason": "focus"},
    )
    x = result(c, last_seq(r))
    assert x["result"] == "applied"
    act = c.get(f"{BASE}/activity", params={"run": RUN}).json()
    events = [e for st in act["steps"] for e in st["events"]]
    mine = next(e for e in events if e["event"]["id"] == x["event_id"])
    assert mine["event"]["kind"] == "user_edit"
    [d] = mine["directives"]
    assert d["kind"] == "redirect" and d["status"] == "executed" and d["source"] == "user"
    bad = c.post(
        f"/runs/{RUN}/redirect",
        json={"instance_id": "nobody#1", "instructions": "x", "reason": "r"},
    )
    assert bad.status_code == 422 and "no role instance" in bad.json()["detail"]


def test_flag_and_withdraw_a_claim(paused: tuple[TestClient, Path]) -> None:
    c, _ = paused
    claims = c.get(f"{BASE}/claims", params={"run": RUN}).json()["claims"]
    assert claims, "the setup pass wrote claims"
    cid = claims[0]["claim"]["id"]
    x = result(
        c, last_seq(c.post(f"/runs/{RUN}/flags", json={"claim_id": cid, "reason": "misread"}))
    )
    assert x["result"] == "applied"
    s = c.get(f"/runs/{RUN}/operator").json()
    assert [f["claim_id"] for f in s["flags"]] == [cid]
    again = c.post(f"/runs/{RUN}/flags", json={"claim_id": cid, "reason": "again"})
    assert again.status_code == 422 and "already flagged" in again.json()["detail"]
    ch = c.get(f"{BASE}/changelog", params={"run": RUN}).json()
    assert [a["action"] for a in ch["operator_actions"]][-1] == "flag_claim"
    assert ch["operator_actions"][-1]["details"]["claim_id"] == cid
    assert ch["operator_actions"][-1]["by"] == "user"
    w = c.post(f"/runs/{RUN}/flags/withdraw", json={"claim_id": cid, "reason": "my mistake"})
    assert result(c, last_seq(w))["result"] == "applied"
    assert c.get(f"/runs/{RUN}/operator").json()["flags"] == []
    none = c.post(f"/runs/{RUN}/flags/withdraw", json={"claim_id": cid, "reason": "x"})
    assert none.status_code == 422 and "no active flag" in none.json()["detail"]
    unknown = c.post(f"/runs/{RUN}/flags", json={"claim_id": "clm_nope", "reason": "x"})
    assert unknown.status_code == 422


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("budget", {"reason": "nothing to change"}),
        ("budget", {"per_day": 1000}),  # no reason
        ("budget", {"per_day": 1000, "reason": "r", "max_tokens_per_run": 1}),  # not settable
        ("redirect", {"instance_id": "a#1", "instructions": "x" * 2001, "reason": "r"}),
        ("flags", {"claim_id": "", "reason": "r"}),
        ("flags", {"claim_id": "clm_x", "reason": "r", "tool": "submit_plan"}),
    ],
)
def test_malformed_requests_are_422(
    paused: tuple[TestClient, Path], path: str, payload: dict[str, Any]
) -> None:
    c, _ = paused
    assert c.post(f"/runs/{RUN}/{path}", json=payload).status_code == 422


def test_the_guards_apply(paused: tuple[TestClient, Path]) -> None:
    c, _ = paused
    ok = {"per_day": 100_000, "reason": "r"}
    assert (
        c.post(
            f"/runs/{RUN}/budget",
            content="per_day=1",
            headers={"content-type": "application/x-www-form-urlencoded"},
        ).status_code
        == 415
    )
    assert (
        c.post(
            f"/runs/{RUN}/budget", json=ok, headers={"origin": "https://evil.example"}
        ).status_code
        == 403
    )
    assert (
        c.post(f"/runs/{RUN}/budget", json=ok, headers={"host": "evil.example"}).status_code == 400
    )


def test_runs_outside_the_api_take_no_actions(runs_root: Path) -> None:
    from harness.api.app import create_app

    with TestClient(create_app(runs_root), base_url=LOCAL) as c:
        r = c.post("/runs/api_test/budget", json={"per_day": 100_000, "reason": "r"})
        assert r.status_code == 409 and "outside the API" in r.json()["detail"]
        assert c.get("/runs/api_test/operator").status_code == 409
