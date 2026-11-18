"""Cross-site protection (phase 5b; docs/decisions.md "API: threat model"): Host allowlist
(DNS rebinding), foreign Origin, Sec-Fetch-Site, JSON-only state changes, and no CORS."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from api_run import LOCAL, ROOT, START
from fastapi.testclient import TestClient
from spawn_worker import NoLauncher

from harness.api.app import create_app

SCENARIOS = ROOT / "tests" / "fixtures" / "scenarios"
BODY = {
    "scenario": "mini_api.yaml",
    "start": START.isoformat(),
    "end": "2026-11-03T14:00:00Z",
    "max_llm_calls": 10,
    "max_tokens": 1000,
}


@pytest.fixture
def app_and_launcher(tmp_path: Path) -> tuple[Any, NoLauncher]:
    launcher = NoLauncher()
    return create_app(tmp_path, launcher=launcher, scenario_roots=[SCENARIOS]), launcher


@pytest.mark.parametrize("host", ["localhost:8000", "127.0.0.1:8000", "LOCALHOST:8000"])
def test_local_hosts_are_served(app_and_launcher: Any, host: str) -> None:
    app, _ = app_and_launcher
    with TestClient(app, base_url=f"http://{host}") as c:
        assert c.get("/runs").status_code == 200


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8000", "localhost:9999", "0.0.0.0:8000", "testserver", ""],
)
def test_any_other_host_is_refused_dns_rebinding(app_and_launcher: Any, host: str) -> None:
    app, launcher = app_and_launcher
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get("/runs", headers={"host": host}).status_code == 400
        r = c.post("/runs", json=BODY, headers={"host": host})
        assert r.status_code == 400
    assert launcher.launched == []


def test_the_port_is_part_of_the_host(tmp_path: Path) -> None:
    app = create_app(tmp_path, launcher=NoLauncher(), hosts={"localhost:8123"})
    with TestClient(app, base_url="http://localhost:8123") as c:
        assert c.get("/runs").status_code == 200
        assert c.get("/runs", headers={"host": "localhost:8000"}).status_code == 400


@pytest.mark.parametrize("origin", ["http://evil.example", "http://localhost:9999", "null"])
def test_a_foreign_origin_is_refused(app_and_launcher: Any, origin: str) -> None:
    app, launcher = app_and_launcher
    with TestClient(app, base_url=LOCAL) as c:
        assert c.post("/runs", json=BODY, headers={"origin": origin}).status_code == 403
        assert c.get("/runs", headers={"origin": origin}).status_code == 403
    assert launcher.launched == []


def test_the_apps_own_origin_is_allowed(app_and_launcher: Any) -> None:
    app, launcher = app_and_launcher
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", json=BODY, headers={"origin": "http://localhost:8000"})
        assert r.status_code == 201, r.text
    assert len(launcher.launched) == 1


def test_sec_fetch_site_cross_site_is_refused(app_and_launcher: Any) -> None:
    app, _ = app_and_launcher
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", json=BODY, headers={"sec-fetch-site": "cross-site"})
        assert r.status_code == 403
        assert c.get("/runs", headers={"sec-fetch-site": "same-origin"}).status_code == 200


@pytest.mark.parametrize(
    "ctype", [None, "text/plain", "application/x-www-form-urlencoded", "multipart/form-data"]
)
def test_state_changes_need_json(app_and_launcher: Any, ctype: str | None) -> None:
    app, launcher = app_and_launcher
    headers = {"content-type": ctype} if ctype else {}
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post("/runs", content=json.dumps(BODY), headers=headers)
        assert r.status_code == 415, r.text
        assert c.post("/runs/x/pause", headers=headers).status_code == 415
        assert c.request("DELETE", "/runs/x", headers=headers).status_code == 415
    assert launcher.launched == []


def test_a_cross_site_form_post_never_reaches_a_route(app_and_launcher: Any) -> None:
    """What a malicious page can send without a preflight: a form POST from its own origin."""
    app, launcher = app_and_launcher
    with TestClient(app, base_url=LOCAL) as c:
        r = c.post(
            "/runs",
            data={"scenario": "mini_api.yaml"},
            headers={"origin": "http://evil.example", "sec-fetch-site": "cross-site"},
        )
        assert r.status_code in (403, 415)
    assert launcher.launched == []


def test_there_is_no_cors(app_and_launcher: Any) -> None:
    app, _ = app_and_launcher
    with TestClient(app, base_url=LOCAL) as c:
        pre = c.options(
            "/runs",
            headers={
                "origin": "http://localhost:8000",
                "access-control-request-method": "POST",
                "access-control-request-headers": "content-type",
            },
        )
        assert "access-control-allow-origin" not in pre.headers
        got = c.get("/runs", headers={"origin": "http://localhost:8000"})
        assert got.status_code == 200 and "access-control-allow-origin" not in got.headers
    names = [getattr(m.cls, "__name__", repr(m.cls)) for m in app.user_middleware]
    assert names and not any("cors" in n.lower() for n in names), names
