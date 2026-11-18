"""The web app (phase-5.md §5c): frontend at /, API under /api, security headers, and the
frontend's own hygiene (no CDN or external URL, no HTML injection sinks, local fonts with licences,
tokens identical to the mockup's)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from api_run import LOCAL, ROOT, SCENARIO_ID
from conftest import open_data
from fastapi.testclient import TestClient

from harness.api.web import APP_DIR, CSP, create_web_app


@pytest.fixture(scope="module")
def web(runs_root: Path) -> Iterator[TestClient]:
    app = create_web_app(runs_root, open_data)
    with TestClient(app, base_url=LOCAL) as c:
        yield c
    app.state.api.state.registry.close()


def test_the_frontend_is_served_at_the_root(web: TestClient) -> None:
    r = web.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert '<div id="app"' in r.text
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-content-type-options"] == "nosniff"
    css = web.get("/styles/tokens.css")
    assert css.status_code == 200 and "--brand" in css.text
    assert web.get("/vendor/fonts/Inter-latin.woff2").status_code == 200


def test_the_api_is_under_api(web: TestClient) -> None:
    r = web.get(f"/api/scenarios/{SCENARIO_ID}/forecasts")
    assert r.status_code == 200 and r.json()["forecasts"]
    assert "content-security-policy" not in r.headers  # the app's policy is for its pages
    assert web.get("/api/runs").status_code == 200
    assert web.get("/scenarios").status_code == 404  # no API at the root any more


def test_the_guard_covers_pages_and_api(web: TestClient) -> None:
    for path in ("/", "/styles/tokens.css", "/api/runs"):
        assert web.get(path, headers={"host": "evil.example"}).status_code == 400, path
    r = web.post("/api/runs", json={}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403
    assert web.post("/api/runs", content="{}").status_code == 415


def test_csp_allows_only_this_origin() -> None:
    parts = dict(p.split(" ", 1) for p in CSP.split("; "))
    assert parts["default-src"] == "'self'" and parts["script-src"] == "'self'"
    assert parts["frame-ancestors"] == "'none'" and parts["object-src"] == "'none'"
    assert "unsafe" not in CSP and "http" not in CSP


# ------------------------------------------------------------------ frontend hygiene

SOURCES = sorted(p for p in APP_DIR.rglob("*") if p.suffix in {".html", ".css", ".js"})


def test_the_frontend_has_sources() -> None:
    assert (APP_DIR / "index.html") in SOURCES


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: str(p.relative_to(APP_DIR)))
def test_no_external_urls_and_no_html_injection(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    # the SVG/XHTML namespace names are identifiers, not network addresses
    urls = re.sub(r"http://www\.w3\.org/(2000/svg|1999/xhtml)", "", text)
    assert not re.search(r"https?://", urls), "no CDN or external URL: everything is local"
    if path.suffix == ".js":
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            assert sink not in text, f"{sink}: text from the API must go through textContent"
        assert "new Function" not in text
        assert not re.search(r"setAttribute\(\s*[\"']style", text), "inline style is blocked by CSP"
        if path.name != "dom.js":
            assert ".append(" not in text, "use dom.add(): the DOM's append turns null into text"
    if path.suffix == ".html":
        assert not re.search(r"\son[a-z]+\s*=", text), "no inline event handlers (CSP)"
        assert not re.search(r"<script(?![^>]*\bsrc=)", text), "no inline script (CSP)"
        assert not re.search(r"\sstyle\s*=", text), "no inline style (CSP)"


def test_tokens_are_the_mockups_tokens() -> None:
    mock = (ROOT / "docs" / "mockups" / "design-tokens.css").read_text(encoding="utf-8")
    assert (APP_DIR / "styles" / "tokens.css").read_text(encoding="utf-8") == mock


def test_fonts_are_local_with_their_licences() -> None:
    fonts = APP_DIR / "vendor" / "fonts"
    css = (fonts / "fonts.css").read_text(encoding="utf-8")
    for family, stem in (
        ("Inter", "Inter"),
        ("Space Grotesk", "SpaceGrotesk"),
        ("JetBrains Mono", "JetBrainsMono"),
    ):
        assert f"font-family: '{family}'" in css
        assert f"url('./{stem}-latin.woff2')" in css
        assert (fonts / f"{stem}-latin.woff2").stat().st_size > 10_000
        assert "Open Font License" in (fonts / f"{stem}-OFL.txt").read_text(encoding="utf-8")
