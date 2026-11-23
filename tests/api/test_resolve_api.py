"""Resolving escalations through the API (phase 5g), on a run started through the API and paused
after its setup pass, in a real worker process.

The API run has no user-edit file, so its scripted replay escalates nothing by itself (the
committed api_test run, built with an edit, does: see test_resolve_replay.py). The fixture
therefore stages two escalations in the paused run's store as the verifier panel writes them: a
new estimate version and an escalated review of it. One has LLM gates only; the other a failed
code gate (accept is refused). Accept / reject are validated by code (422), applied by the worker
and recorded as user edits; runs outside the API show the queue read-only (409)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from api_run import LOCAL, START
from fastapi.testclient import TestClient
from spawn_worker import SpawnLauncher
from test_operator_api import last_seq, wait
from test_runs_control import body, make

from harness.core.models import GateResult, ImpactEstimate, Verification
from harness.store import EscalationRecord, RunStore
from harness.verify.accepted import verification_id

RUN = "esc_api"
BASE = "/scenarios/scn_mini_api"
LLM_FAIL = GateResult(gate="reasoning_review", kind="llm", status="fail", reasons=["sign logic"])
CODE_FAIL = GateResult(gate="rationale_ids", kind="code", status="fail", reasons=["doc_0127"])
ESCALATION = GateResult(gate="escalation", kind="code", status="fail", reasons=["3 in a row"])


def queue(c: TestClient, run: str = RUN) -> list[dict[str, Any]]:
    r = c.get("/escalations", params={"run": run})
    assert r.status_code == 200, r.text
    return list(r.json()["escalations"])


def by_subject(c: TestClient) -> dict[str, dict[str, Any]]:
    return {e["subject_id"]: e for e in queue(c)}


def result(c: TestClient, seq: int) -> dict[str, Any]:
    return wait(
        lambda: next(x for x in c.get(f"/runs/{RUN}").json()["commands"] if x["seq"] == seq),
        lambda x: x.get("result") is not None,
    )


def stage(store_path: Path, run_id: str = RUN) -> dict[str, str]:
    """Two escalations at START, written as the panel would: {"llm": subject, "code": subject}."""
    out: dict[str, str] = {}
    with RunStore.open(store_path, scenario_id="scn_mini_api") as s:
        view = s.objects.as_of(START)
        ests = sorted(
            (e for e in view.query(ImpactEstimate) if (e.created_by or "").startswith("impact_")),
            key=lambda e: e.id,
        )
        assert len(ests) >= 2, "the setup pass wrote analyst estimates"
        for n, (kind, est, gates) in enumerate(
            [("llm", ests[0], [LLM_FAIL, ESCALATION]), ("code", ests[1], [CODE_FAIL, ESCALATION])],
            start=1,
        ):
            new = est.next_version(created_at=START, rationale=(est.rationale or "") + " (revised)")
            s.objects.put(new)
            vid = verification_id(est.id)
            prev = s.objects.get(vid)
            fields: dict[str, Any] = dict(
                created_at=START, subject_version=new.version, as_of=START, event_id="evt_setup",
                change="status", gates=gates, outcome="escalated", reasons=["staged"],
            )  # fmt: skip
            if isinstance(prev, Verification):
                v = prev.next_version(**fields)
            else:
                v = Verification(
                    id=vid, subject_id=est.id, subject_kind="estimate", target_id=est.target_id,
                    outcome_id=est.outcome_id, proposed_by=est.created_by, **fields,
                )  # fmt: skip
            s.objects.put(v)
            s.logs.log_escalation(
                EscalationRecord(
                    id=f"esc_{v.id}_v{v.version}_{n}",
                    run_id=run_id,
                    event_id="evt_setup",
                    reason="verifier: staged",
                    links=[f"{est.id}@v{new.version}", f"{v.id}@v{v.version}"],
                    created_at=START,
                )
            )
            out[kind] = est.id
    return out


@pytest.fixture(scope="module")
def escalated(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    root = tmp_path_factory.mktemp("esc")
    launcher = SpawnLauncher()
    app = make(root, launcher)
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", json=body(run_id=RUN, start_paused=True))
        assert r.status_code == 201, r.text
        wait(lambda: c.get(f"/runs/{RUN}").json(), lambda s: s["state"] == "paused")
        wait(
            lambda: c.get(f"/runs/{RUN}/operator").json(),
            lambda s: s["accepting"] and s["instances"],
        )
        subjects = stage(root / RUN / "store.sqlite")
        yield c, subjects
        c.request("DELETE", f"/runs/{RUN}", headers={"content-type": "application/json"})
    launcher.join()


def test_the_queue_shows_the_reviewers_reasons(
    escalated: tuple[TestClient, dict[str, str]],
) -> None:
    c, subjects = escalated
    q = by_subject(c)
    e = q[subjects["llm"]]
    assert e["status"] == "open" and e["subject_version"] >= 2 and e["target_id"]
    assert e["outcome_id"] and e["proposed_by"].startswith("impact_analyst#")
    gates = {g["gate"]: g for g in e["gates"]}
    assert gates["reasoning_review"]["reasons"] == ["sign logic"]
    assert gates["reasoning_review"]["kind"] == "llm"
    assert e["accept_refused"] == []  # the escalation gate is not counted
    assert "verdict" not in e
    assert q[subjects["code"]]["accept_refused"] == ["rationale_ids"]


@pytest.mark.parametrize(
    "payload",
    [
        {"decision": "maybe", "reason": "r"},
        {"decision": "accept"},  # a reason is required
        {"decision": "accept", "reason": " "},
        {"decision": "accept", "reason": "r", "by": "someone"},  # who is not settable
    ],
)
def test_malformed_verdicts_are_422(
    escalated: tuple[TestClient, dict[str, str]], payload: dict[str, Any]
) -> None:
    c, subjects = escalated
    e = by_subject(c)[subjects["code"]]
    r = c.post(f"/runs/{RUN}/escalations/{e['id']}/resolve", json=payload)
    assert r.status_code == 422, r.text


def test_an_unknown_escalation_is_422(escalated: tuple[TestClient, dict[str, str]]) -> None:
    c, _ = escalated
    r = c.post(
        f"/runs/{RUN}/escalations/esc_nothing_here/resolve",
        json={"decision": "reject", "reason": "r"},
    )
    assert r.status_code == 422 and "no escalation" in r.json()["detail"]


def test_accept_after_a_failed_code_gate_is_422_but_reject_is_applied(
    escalated: tuple[TestClient, dict[str, str]],
) -> None:
    c, subjects = escalated
    e = by_subject(c)[subjects["code"]]
    url = f"/runs/{RUN}/escalations/{e['id']}/resolve"
    no = c.post(url, json={"decision": "accept", "reason": "looks fine"})
    assert no.status_code == 422
    assert "accept refused" in no.json()["detail"] and "rationale_ids" in no.json()["detail"]
    x = result(c, last_seq(c.post(url, json={"decision": "reject", "reason": "no source"})))
    assert x["result"] == "applied", x
    after = by_subject(c)[subjects["code"]]
    assert after["status"] == "rejected" and after["verdict"]["decision"] == "reject"
    fc = c.get(f"{BASE}/forecasts", params={"run": RUN}).json()["forecasts"]
    [f] = [f for f in fc if f["target_id"] == e["target_id"]]
    assert f.get("held_estimates", {}).get(subjects["code"]) == "rejected"


def test_accept_is_applied_recorded_and_settles_the_queue(
    escalated: tuple[TestClient, dict[str, str]],
) -> None:
    c, subjects = escalated
    e = by_subject(c)[subjects["llm"]]
    r = c.post(
        f"/runs/{RUN}/escalations/{e['id']}/resolve",
        json={"decision": "accept", "reason": "the interval is fine for this evidence"},
    )
    x = result(c, last_seq(r))
    assert x["result"] == "applied", x
    after = by_subject(c)[subjects["llm"]]
    assert after["status"] == "accepted"
    v = after["verdict"]
    assert (v["decision"], v["by"]) == ("accept", "user")
    assert (
        v["reason"] == "the interval is fine for this evidence" and v["event_id"] == x["event_id"]
    )
    again = c.post(
        f"/runs/{RUN}/escalations/{e['id']}/resolve", json={"decision": "reject", "reason": "r"}
    )
    assert again.status_code == 422 and "already resolved (accepted)" in again.json()["detail"]
    ch = c.get(f"{BASE}/changelog", params={"run": RUN}).json()
    last = ch["operator_actions"][-1]
    assert (last["action"], last["by"]) == ("resolve_escalation", "user")
    assert last["details"]["decision"] == "accept"
    assert last["details"]["escalation_id"] == e["id"]
    act = c.get(f"{BASE}/activity", params={"run": RUN}).json()
    evs = [ev for s in act["steps"] for ev in s["events"] if ev["event"]["id"] == x["event_id"]]
    [ev] = evs
    assert [d["kind"] for d in ev["directives"]] == ["noop"]  # no role woke for it
    # before the verdict, the queue read at that time still says open
    fc = c.get(f"{BASE}/forecasts", params={"run": RUN}).json()["forecasts"]
    [f] = [f for f in fc if f["target_id"] == e["target_id"]]
    assert subjects["llm"] not in f.get("held_estimates", {})


def test_runs_outside_the_api_show_the_queue_read_only(runs_root: Path) -> None:
    from harness.api.app import create_app

    with TestClient(create_app(runs_root), base_url=LOCAL) as c:
        [e] = queue(c, "api_test")
        assert e["status"] == "open" and e["gates"]
        r = c.post(
            f"/runs/api_test/escalations/{e['id']}/resolve",
            json={"decision": "reject", "reason": "r"},
        )
        assert r.status_code == 409 and "outside the API" in r.json()["detail"]
