"""GET /scenarios and /scenarios/{id}; run selection and as_of handling (phase-5.md §5a)."""

from __future__ import annotations

from pathlib import Path

import pytest
from api_run import END, LOCAL, SCENARIO_ID, START
from conftest import SHORT_END, open_data
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.core.models import ImpactTarget
from harness.store import RunStore


def test_lists_the_scenario_with_both_runs(client: TestClient) -> None:
    body = client.get("/scenarios").json()
    [s] = body["scenarios"]
    assert s["scenario_id"] == SCENARIO_ID
    assert s["question"].startswith("How would")
    assert [r["run_id"] for r in s["runs"]] == ["api_test", "api_short"]  # latest first
    full, short = s["runs"]
    assert full["kind"] == "replay" and full["orchestrator"] == "rule" and full["finished"]
    assert full["step_seconds"] == 3600  # from run_manifest.json; the frontend's clock step
    assert full["run_clock"] == END.isoformat().replace("+00:00", "Z")
    assert short["run_clock"] == SHORT_END.isoformat().replace("+00:00", "Z")


def test_scenario_detail_reads_the_latest_run(client: TestClient, store: RunStore) -> None:
    body = client.get(f"/scenarios/{SCENARIO_ID}").json()
    assert body["meta"]["run_id"] == "api_test"
    assert body["meta"]["as_of"] == body["meta"]["run_clock"]  # no as_of: the run's clock
    assert body["scenario"]["id"] == SCENARIO_ID
    assert {d["contract_id"] for d in body["drivers"]} == {"HOUSE_D", "SENATE_D", "GOV_XX"}
    assert len(body["outcomes"]) == 6
    assert [t["id"] for t in body["targets"]] == [t.id for t in store.objects.query(ImpactTarget)]
    assert {a["id"] for a in body["actors"]} == {"act_ACT_SENATE_R", "act_ACT_SENATE_D"}
    assert "discovery" not in body  # not a discovery run: absent, not null


def test_run_parameter_picks_a_run(client: TestClient) -> None:
    body = client.get(f"/scenarios/{SCENARIO_ID}", params={"run": "api_short"}).json()
    assert body["meta"]["run_id"] == "api_short"
    assert body["meta"]["run_clock"] == "2026-11-03T12:00:00Z"
    assert client.get(f"/scenarios/{SCENARIO_ID}", params={"run": "nope"}).status_code == 404


def test_unknown_scenario_is_404(client: TestClient) -> None:
    r = client.get("/scenarios/scn_nope")
    assert r.status_code == 404 and "scn_nope" in r.json()["detail"]


def test_naive_or_bad_as_of_is_422(client: TestClient) -> None:
    for bad in ("2026-11-03T12:00:00", "yesterday"):
        r = client.get(f"/scenarios/{SCENARIO_ID}", params={"as_of": bad})
        assert r.status_code == 422, bad


def test_as_of_after_the_clock_is_limited_to_it(client: TestClient) -> None:
    body = client.get(f"/scenarios/{SCENARIO_ID}", params={"as_of": "2030-01-01T00:00:00Z"}).json()
    assert body["meta"]["as_of"] == body["meta"]["run_clock"]


def test_as_of_with_an_offset_is_read_as_utc(client: TestClient) -> None:
    body = client.get(
        f"/scenarios/{SCENARIO_ID}", params={"as_of": "2026-11-03T14:00:00+02:00"}
    ).json()
    assert body["meta"]["as_of"] == "2026-11-03T12:00:00Z"


def test_before_the_run_started_the_scenario_did_not_exist(client: TestClient) -> None:
    early = START.replace(hour=5).isoformat()
    assert client.get(f"/scenarios/{SCENARIO_ID}", params={"as_of": early}).status_code == 404


def test_a_default_run_is_listed_and_must_exist(runs_root: Path) -> None:
    plain = create_app(runs_root, open_data)
    with TestClient(plain, base_url=LOCAL) as c:
        assert "default_run" not in c.get("/scenarios").json()  # unset: absent
    plain.state.registry.close()
    app = create_app(runs_root, open_data, default_run="api_short")
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get("/scenarios").json()["default_run"] == "api_short"
    app.state.registry.close()
    with pytest.raises(ValueError, match="no_such_run"):
        create_app(runs_root, open_data, default_run="no_such_run")
