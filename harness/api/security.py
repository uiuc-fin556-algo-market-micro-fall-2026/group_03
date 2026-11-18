"""Cross-site protection for a local, unauthenticated API (phase 5b; docs/decisions.md
"API: threat model").

The API has no login: it runs in the dev container and is published on the host's 127.0.0.1 only.
The remaining risk is **another web page open in the same browser** making requests to it. So every
request is checked, before any route runs:

- **Host** must be one of the allowed ``host:port`` values (default ``localhost:8000`` and
  ``127.0.0.1:8000``): a DNS-rebinding page reaches 127.0.0.1 under its own host name, which this
  refuses (400).
- **Origin**, when the browser sends one, must be one of the allowed origins (403). Browsers send it
  on every cross-origin request and on every POST/DELETE.
- **Sec-Fetch-Site: cross-site** is refused (403), for browsers that send it.
- **POST and DELETE need ``Content-Type: application/json``** (415). A plain HTML form or a
  "simple" cross-site fetch can't set it without a CORS preflight, and there is **no CORS
  middleware**, so a preflight never succeeds.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

from fastapi import Request, Response
from fastapi.responses import JSONResponse

DEFAULT_PORT = 8000
STATE_CHANGING = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def allowed_hosts(port: int = DEFAULT_PORT) -> frozenset[str]:
    return frozenset({f"localhost:{port}", f"127.0.0.1:{port}"})


class RequestGuard:
    def __init__(self, hosts: Iterable[str]) -> None:
        self.hosts = frozenset(h.lower() for h in hosts)
        self.origins = frozenset(f"http://{h}" for h in self.hosts)

    def problem(self, request: Request) -> tuple[int, str] | None:
        host = request.headers.get("host", "").lower()
        if host not in self.hosts:
            return 400, "this API only answers requests for " + " or ".join(sorted(self.hosts))
        origin = request.headers.get("origin")
        if origin is not None and origin.lower() not in self.origins:
            return 403, "cross-origin requests are refused"
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            return 403, "cross-site requests are refused"
        if request.method in STATE_CHANGING:
            ctype = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                return 415, "state-changing requests need Content-Type: application/json"
        return None

    async def __call__(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        found = self.problem(request)
        if found is not None:
            status, detail = found
            return JSONResponse(status_code=status, content={"detail": detail})
        return await call_next(request)
