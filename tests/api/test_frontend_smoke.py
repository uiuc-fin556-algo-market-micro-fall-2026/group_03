"""Every view rendered in Node against a real server over the fixture run (phase 5c).

Starts uvicorn on a free localhost port and runs ``tests/app/smoke/views.mjs``, which renders all
nine views at three times through a minimal DOM, clicks a matrix cell and every evidence-graph box,
and fails on an exception, on "NaN"/"undefined"/"null" in the text, or on a null shown as a
number. Before a browser exists (phase 5c, until the container rebuild) this is the check that the
views run at all.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from api_run import ROOT
from conftest import open_data

from harness.api.security import allowed_hosts
from harness.api.web import create_web_app

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def server(runs_root: Path) -> Iterator[str]:
    port = _free_port()
    app = create_web_app(runs_root, open_data, hosts=allowed_hosts(port))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 60
    while not srv.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://localhost:{port}"
    srv.should_exit = True
    t.join(10)
    app.state.api.state.registry.close()


def test_every_view_renders_without_errors(server: str) -> None:
    script = ROOT / "tests" / "app" / "smoke" / "views.mjs"
    r = subprocess.run(
        ["node", str(script), server], capture_output=True, text=True, timeout=300, cwd=ROOT
    )
    assert r.returncode == 0, f"{r.stdout[-4000:]}\n{r.stderr[-2000:]}"
    assert '"problems": []' in r.stdout
