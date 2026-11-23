"""End-to-end in a real browser (phase-5.md "Tests"; Playwright + Chromium from the dev container
image): load the app, scrub to a past time, and check that no forecast version later than that
time is shown, that every shown forecast is the API's version at that time, and that the page
logs no error (a CSP violation would be one). Skipped until Chromium is installed (container
rebuild after phase 4f); the pin in pyproject.toml must match the Dockerfile's.
"""

from __future__ import annotations

import re
import socket
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from api_run import ROOT, SCENARIO_ID
from conftest import open_data

from harness.api.security import allowed_hosts
from harness.api.web import create_web_app

PIN = re.compile(r'"playwright==([\d.]+)"')


def test_the_playwright_pins_agree() -> None:
    """pyproject.toml's playwright pin and the Dockerfile's browser version must be the same."""
    docker = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
    m = re.search(r"ARG PLAYWRIGHT_VERSION=([\d.]+)", docker)
    assert m, "the Dockerfile installs Chromium for Playwright"
    pinned = PIN.search((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    if pinned is None:
        pytest.skip("playwright is not a dev dependency yet")
    assert pinned.group(1) == m.group(1)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except Exception as exc:  # no browser in this container yet
            pytest.skip(f"Chromium is not installed (container rebuild pending): {exc}"[:200])
        yield b
        b.close()


@pytest.fixture(scope="module")
def app_url(runs_root: Path) -> Iterator[str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    app = create_web_app(runs_root, open_data, hosts=allowed_hosts(port))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 60
    while not srv.started:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    yield f"http://localhost:{port}/"
    srv.should_exit = True
    t.join(10)
    app.state.api.state.registry.close()


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def shown(page: Any) -> tuple[str, list[dict[str, str]]]:
    view = page.locator("[data-view]").first
    as_of = view.get_attribute("data-as-of")
    items = page.eval_on_selector_all(
        "[data-forecast]",
        "els => els.map(e => ({id: e.dataset.forecast, version: e.dataset.version,"
        " createdAt: e.dataset.createdAt}))",
    )
    return as_of, items


def test_scrubbing_never_shows_a_later_forecast(browser: Any, app_url: str, store: Any) -> None:
    from harness.core.models import Forecast

    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(f"{app_url}#overview?run=api_test")
    page.wait_for_selector('[data-view="overview"] [data-forecast]', timeout=30_000)

    def check() -> str:
        as_of, items = shown(page)
        assert as_of and items
        view = store.objects.as_of(_t(as_of))
        for it in items:
            assert _t(it["createdAt"]) <= _t(as_of), it
            current = view.get(it["id"])
            assert isinstance(current, Forecast) and str(current.version) == it["version"], it
        return as_of

    late = check()
    rng = page.locator('.scrubber input[type="range"]')
    rng.evaluate(
        "el => { el.value = '150'; el.dispatchEvent(new Event('input', {bubbles: true})) }"
    )
    page.wait_for_function(
        f"() => {{ const v = document.querySelector('[data-view]'); "
        f"return v && v.dataset.asOf !== '{late}' && v.querySelector('[data-forecast]') }}",
        timeout=30_000,
    )
    early = check()
    assert _t(early) < _t(late)
    # nothing from after the scrubber time anywhere on the page
    stamps = page.eval_on_selector_all(
        "[data-created-at]", "els => els.map(e => e.dataset.createdAt)"
    )
    assert all(_t(s) <= _t(early) for s in stamps)
    views = ("matrix", "picks", "evidence", "changelog", "reasoning", "graph", "compare", "setup")
    for view in views:
        page.goto(f"{app_url}#{view}?run=api_test&as_of={early}")
        page.wait_for_selector(f'[data-view="{view}"]', timeout=30_000)
        page.wait_for_load_state("networkidle")
        stamps = page.eval_on_selector_all(
            "[data-created-at]", "els => els.map(e => e.dataset.createdAt)"
        )
        assert all(_t(s) <= _t(early) for s in stamps), view
    assert not errors, errors
    assert SCENARIO_ID


def test_pick_the_winners(browser: Any, app_url: str) -> None:
    """Session 5d: a pick updates the targets in place (no reload), lands in the URL, and a null
    target shows words, never 0; a target opens its picks and links to the evidence graph."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(f"{app_url}#picks?run=api_test&as_of=2026-11-03T12:00:00Z")
    page.wait_for_selector('[data-view="picks"] [data-target="SYN_ENRG"]', timeout=30_000)
    page.wait_for_load_state("networkidle")
    assert "at market odds" in page.inner_text('[data-target="SYN_ENRG"]')
    page.click('[data-contract="SENATE_D"] [data-value="yes"]')
    page.wait_for_function(
        "() => /Rests on 1 of 1 pick/.test(document.querySelector('[data-target=\"SYN_ENRG\"]')"
        ".innerText) && !document.querySelector('[aria-busy=\"true\"]')",
        timeout=30_000,
    )
    assert "picks=SENATE_D%3Ayes" in page.url
    checked = page.get_attribute('[data-contract="SENATE_D"] [data-value="yes"]', "aria-checked")
    assert checked == "true"
    null_row = page.inner_text('[data-target="SYN_NUL1"]')
    assert "No detectable effect" in null_row and "0.0%" not in null_row
    page.click('[data-target="SYN_ENRG"] .pick-row-main')
    page.wait_for_selector("#pick-detail-SYN_ENRG", timeout=10_000)
    assert "Senate" in page.inner_text("#pick-detail-SYN_ENRG")
    href = page.get_attribute("#pick-detail-SYN_ENRG a.btn", "href")
    assert href is not None and href.startswith("#graph?") and "target=SYN_ENRG" in href
    page.reload()  # the picks and the open target come back from the URL
    page.wait_for_selector("#pick-detail-SYN_ENRG", timeout=30_000)
    checked = page.get_attribute('[data-contract="SENATE_D"] [data-value="yes"]', "aria-checked")
    assert checked == "true"
    assert not errors, errors
    page.close()


def test_present_mode_runs_the_whole_replay(browser: Any, app_url: str) -> None:
    """Session 5d: Present plays the run from its start to its end with code-written captions
    (one per frame, never empty), logs no error, and Exit returns to the overview with the rail."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.add_init_script(
        "window.__frames = []; new MutationObserver(() => {"
        " const v = document.querySelector('[data-view=\"present\"]');"
        " const p = v && v.querySelector('.caption-bar p');"
        " if (p) window.__frames.push([v.dataset.asOf, p.textContent]);"
        "}).observe(document, {childList: true, subtree: true});"
    )
    page.goto(f"{app_url}#present?run=api_test")
    page.wait_for_selector('[data-view="present"] .caption-bar', timeout=30_000)
    assert page.evaluate("document.body.classList.contains('presenting')")  # rail hidden
    # The first render is at the run's clock; playback then restarts from the run's start. Renders
    # are debounced (a busy machine may skip a frame), so wait on the recorded frames: an early
    # one first, then the end after it.
    start, end = "2026-11-03T06:00:00Z", "2026-11-04T21:00:00Z"
    page.wait_for_function(
        f"() => {{ const f = window.__frames; const i = f.findIndex(x => x[0] < '{end}');"
        f" return i >= 0 && f.slice(i).some(x => x[0] === '{end}'); }}",
        timeout=120_000,
    )
    frames: list[list[str]] = page.evaluate("window.__frames")
    times = sorted({t for t, _ in frames})
    assert _t(times[0]) <= _t("2026-11-03T09:00:00Z")  # from the start (06:00), give or take
    assert times[-1] == end and len(times) >= 10  # through to its end, step by step
    assert start <= times[0]
    assert all(text.strip() for _, text in frames)  # every frame has a caption
    assert len({text for _, text in frames}) >= 2  # captions follow the replay
    page.click(".caption-bar button")
    page.wait_for_selector('[data-view="overview"]', timeout=30_000)
    assert not page.evaluate("document.body.classList.contains('presenting')")
    assert not errors, errors
    page.close()


def test_nothing_about_a_result_appears_before_it_is_published(browser: Any, app_url: str) -> None:
    """Phase 5f, no look-ahead: before 2026-11-04T06:00Z (when HOUSE_D and SENATE_D publish their
    results; scheduled for 00:00) no screen shows a result, its value or its publish time; the
    scrubber shows only the scheduled resolve time."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    early = "2026-11-03T12:00:00Z"
    views = ("overview", "matrix", "picks", "compare", "graph", "evidence", "reasoning")
    for view in (*views, "changelog", "setup"):
        page.goto(f"{app_url}#{view}?run=api_test&as_of={early}")
        page.wait_for_selector(f'[data-view="{view}"]', timeout=30_000)
        page.wait_for_load_state("networkidle")
        text = page.inner_text("body")
        for leak in ("Result published", "Resolved:", "resolved no", "resolved yes", "Nov 4 06:00"):
            assert leak not in text, f"{view}: {leak!r} shown before the result is published"
        titles = page.eval_on_selector_all("[title]", "els => els.map(e => e.title).join(' | ')")
        assert "published" not in titles, view
        assert page.locator(".scrubber .tick.resolution").count() == 0, view
        assert page.locator(".scrubber .tick.scheduled").count() >= 1, view
        assert "Scheduled to resolve Nov 4 00:00" in text, view
    # once published, the result shows at its publish time
    page.goto(f"{app_url}#overview?run=api_test&as_of=2026-11-04T06:00:00Z")
    page.wait_for_selector('[data-view="overview"]', timeout=30_000)
    page.wait_for_load_state("networkidle")
    assert "Result published Nov 4 06:00" in page.inner_text("body")
    assert not errors, errors
    page.close()


def test_the_opening_pass_counts_on_the_rail_and_in_the_timeline(
    browser: Any, app_url: str
) -> None:
    """Phase 5g: at the run's start the opening research pass is the only activity. The timeline
    shows it as a card, the rail's AI-reasoning count is 1 (not 0), and the run's LLM calls show."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    for as_of in ("2026-11-03T06:00:00Z", "2026-11-04T12:00:00Z"):
        page.goto("about:blank")  # a fresh load each time: no stale rail from the last time
        page.goto(f"{app_url}#reasoning?run=api_test&as_of={as_of}")
        page.wait_for_selector('[data-view="reasoning"]', timeout=30_000)
        page.wait_for_selector(".episode[data-opening]", timeout=30_000)
        page.wait_for_selector("[data-budget='run']", timeout=30_000)
        page.wait_for_load_state("networkidle")
        # the rail refreshes after the view: wait until it has caught up with this time
        page.wait_for_function(
            "() => { const c = document.querySelector(\"a[href*='#reasoning'] .count\");"
            " return c && Number(c.textContent) ==="
            " document.querySelectorAll('.episode').length; }",
            timeout=30_000,
        )
        cards = page.locator(".episode").count()
        nav = page.locator("a[href*='#reasoning'] .count").inner_text()
        assert int(nav) == cards >= 1, as_of
        assert "Opening research pass" in page.inner_text(".episode[data-opening]")
        run_row = page.inner_text("[data-budget='run']")
        used, cap = (int(x) for x in run_row.split("this run")[1].split("/"))
        assert used >= 1 and cap == 100
        if as_of == "2026-11-03T06:00:00Z":
            assert cards == 1  # only the opening pass at the run's start
    assert not errors, errors
    page.close()


def test_the_queue_of_a_run_outside_the_api_is_read_only(browser: Any, app_url: str) -> None:
    """Phase 5g: the committed run was not started through the API: its escalation shows with
    the reviewers' reasons, and no accept / reject form."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{app_url}#reasoning?run=api_test&as_of=2026-11-04T12:00:00Z")
    page.wait_for_selector('.esc-item[data-status="open"]', timeout=30_000)
    page.wait_for_load_state("networkidle")
    assert page.locator(".esc-queue [data-readonly]").count() == 1
    assert page.locator(".esc-form").count() == 0
    assert page.locator(".esc-item li[data-gate]").count() >= 1
    assert not errors, errors
    page.close()
