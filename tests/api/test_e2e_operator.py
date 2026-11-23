"""Operator actions in a real browser (phase 5e): on a paused run started through the API, change
the budget and redirect a role from the AI reasoning screen, flag and withdraw a claim from the
Evidence screen; each shows as applied, and the page logs no error (CSP included)."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from api_run import ROOT
from conftest import open_data
from spawn_worker import SpawnLauncher
from test_e2e_browser import browser  # noqa: F401  (the shared Chromium fixture)
from test_resolve_api import stage
from test_runs_control import body

from harness.api.security import allowed_hosts
from harness.api.web import create_web_app

RUN = "op_ui"
ROOTS: dict[str, Path] = {}  # the fixture's runs folder


@pytest.fixture(scope="module")
def live_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("op_ui")
    ROOTS["root"] = root
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    launcher = SpawnLauncher()
    app = create_web_app(
        root,
        open_data,
        launcher=launcher,
        scenario_roots=[ROOT / "tests" / "fixtures" / "scenarios"],
        hosts=allowed_hosts(port),
    )
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    while not srv.started:
        time.sleep(0.05)
    url = f"http://localhost:{port}/"
    api = httpx.Client(
        base_url=f"{url}api", headers={"content-type": "application/json"}, timeout=60
    )
    r = api.post("/runs", json=body(run_id=RUN, start_paused=True))
    assert r.status_code == 201, r.text
    deadline = time.monotonic() + 120
    while not api.get(f"/runs/{RUN}/operator").json().get("instances"):
        assert time.monotonic() < deadline, "the run's setup pass did not finish"
        time.sleep(0.1)
    yield url
    api.request("DELETE", f"/runs/{RUN}")
    launcher.join()
    srv.should_exit = True
    t.join(10)
    app.state.api.state.registry.close()


def test_operator_actions_from_the_ui(browser: Any, live_url: str) -> None:  # noqa: F811
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(f"{live_url}#reasoning?run={RUN}")
    page.wait_for_selector('form[data-form="budget"]', timeout=30_000)

    # a budget above the scenario's limit is refused by the form, before any request
    page.fill('form[data-form="budget"] input[name="per_day"]', "99000000")
    page.fill('form[data-form="budget"] input[name="reason"]', "too much")
    page.click('form[data-form="budget"] button[type="submit"]')
    page.wait_for_selector('form[data-form="budget"] .form-error', timeout=5_000)
    assert "scenario's limit" in page.inner_text('form[data-form="budget"] .form-error')

    page.fill('form[data-form="budget"] input[name="per_day"]', "400000")
    page.fill('form[data-form="budget"] input[name="reason"]', "slow down")
    page.click('form[data-form="budget"] button[type="submit"]')
    page.wait_for_selector('.op-list li[data-state="applied"]', timeout=30_000)
    assert "Budget: 400,000 tokens/day" in page.inner_text(".op-list")

    page.select_option('form[data-form="redirect"] select', index=1)
    page.fill('form[data-form="redirect"] textarea', "only look at permits")
    page.fill('form[data-form="redirect"] input[name="reason"]', "focus")
    page.click('form[data-form="redirect"] button[type="submit"]')
    page.wait_for_function(
        "() => document.querySelectorAll('.op-list li[data-state=\"applied\"]').length >= 2",
        timeout=30_000,
    )
    # both show in the timeline as operator actions, at the clock the worker had reached
    page.wait_for_selector(".episode-title:has-text('Operator action')", timeout=10_000)

    page.goto(f"{live_url}#evidence?run={RUN}")
    page.wait_for_selector(".claim-card .flag-box button", timeout=30_000)
    card = page.locator(".claim-card[data-claim]").first
    card.locator(".flag-box button").click()
    card.locator(".flag-form input").fill("the quote is misread")
    card.locator(".flag-form button[type='submit']").click()
    page.wait_for_selector(".claim-card .pill.warn:has-text('Flagged by you')", timeout=30_000)
    card = page.locator(".claim-card[data-claim]").first
    card.locator(".flag-box button:has-text('Withdraw flag')").click()
    card.locator(".flag-form input").fill("my mistake")
    card.locator(".flag-form button[type='submit']").click()
    page.wait_for_function(
        "() => !document.querySelector('.claim-card .pill.warn')", timeout=30_000
    )
    assert not errors, errors
    page.close()


def test_resolve_escalations_from_the_ui(browser: Any, live_url: str) -> None:  # noqa: F811
    """Phase 5g: the queue shows each item's gates and reasons; accept is disabled after a failed
    code gate; a verdict with a reason is applied by the worker and settles the item."""
    subjects = stage(ROOTS["root"] / RUN / "store.sqlite", RUN)
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(f"{live_url}#reasoning?run={RUN}")
    page.wait_for_selector('.esc-item[data-status="open"] .esc-form', timeout=30_000)
    # the flag test above may have left one real escalation too (its proposer could not revise)
    assert page.locator(".esc-item").count() >= 2
    before = page.locator('.esc-item[data-status="open"]').count()
    items = {
        s: page.locator(f".esc-item:has-text('version'):has(li[data-gate='{g}'])")
        for s, g in (("llm", "reasoning_review"), ("code", "rationale_ids"))
    }
    code = items["code"]
    assert code.locator("button:has-text('Accept')").is_disabled()
    assert "Only reject is possible" in code.inner_text()
    llm = items["llm"]
    assert "sign logic" in llm.inner_text()  # the reviewer's reason, in full
    llm.locator("button:has-text('Accept')").click()  # no reason yet: refused by the form
    page.wait_for_selector(".esc-item .form-error", timeout=5_000)
    llm.locator("input[name='reason']").fill("the chain holds")
    llm.locator("button:has-text('Accept')").click()
    page.wait_for_selector('.esc-item[data-status="accepted"]', timeout=30_000)
    done = page.locator('.esc-item[data-status="accepted"]')
    assert "Accepted by user" in done.inner_text() and "the chain holds" in done.inner_text()
    page.wait_for_function(
        "n => [...document.querySelectorAll('.rail-row')].some(r =>"
        " r.textContent.startsWith('Escalations open') && r.textContent.endsWith(String(n)))",
        arg=before - 1,
        timeout=30_000,
    )
    assert subjects["llm"].removeprefix("est_") in done.inner_text()  # the short id
    assert not errors, errors
    page.close()
