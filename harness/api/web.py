"""The web app (phase-5.md §5c): the API under ``/api`` and the frontend (``app/``) at ``/``.

One server, one port. The request guard (:mod:`harness.api.security`) covers both. Responses for
the frontend carry a strict Content-Security-Policy: everything from this origin only, so no CDN
load can happen even by accident, no inline script, no framing. ``/api`` responses don't carry it
(FastAPI's ``/api/docs`` page loads Swagger UI from a CDN; it is a developer page, not the app).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from harness.api.app import OpenData, create_app
from harness.api.control import Launcher
from harness.api.security import RequestGuard, allowed_hosts

APP_DIR = Path(__file__).resolve().parents[2] / "app"

CSP = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    )
)
PAGE_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",  # a reload after an edit shows the edit
}


async def _page_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    if not request.url.path.startswith("/api"):
        for k, v in PAGE_HEADERS.items():
            response.headers.setdefault(k, v)
    return response


def create_web_app(
    runs_root: Path,
    open_data: OpenData | None = None,
    *,
    app_dir: Path = APP_DIR,
    launcher: Launcher | None = None,
    scenario_roots: Iterable[Path] = (Path("scenarios"),),
    hosts: Iterable[str] | None = None,
    env: Mapping[str, str] | None = None,
    stream_poll: float = 0.5,
    default_run: str | None = None,
) -> FastAPI:
    allowed = frozenset(hosts if hosts is not None else allowed_hosts())
    api = create_app(
        runs_root,
        open_data,
        launcher=launcher,
        scenario_roots=scenario_roots,
        hosts=allowed,
        env=env,
        stream_poll=stream_poll,
        default_run=default_run,
    )
    web = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    web.state.api = api
    web.middleware("http")(_page_headers)
    web.middleware("http")(RequestGuard(allowed))  # added last = runs first
    web.mount("/api", api)
    web.mount("/", StaticFiles(directory=app_dir, html=True), name="app")
    return web
