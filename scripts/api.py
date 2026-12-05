"""Serve the web app: the API under /api and the frontend at / (phase-5.md §5a, §5c).
`make app` (and its alias `make api`)

    uv run python scripts/api.py [--runs-dir runs] [--host 0.0.0.0] [--port 8000]

Binds 0.0.0.0 inside the container so the published port reaches it; the container publishes it
on the host's 127.0.0.1 only (SETUP.md), so it is never reachable from other machines. Builds the
file-store adapter for each run's dataset here, so ``harness/api`` never imports an adapter.
Prints no environment values.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from harness.api.security import allowed_hosts
from harness.api.web import create_web_app
from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import DataSource


def open_data(dataset: Path) -> DataSource:
    return FileStoreAdapter(dataset)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs-dir", type=Path, default=Path("runs"))
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--run", help="the run the app opens when its URL names none")
    args = ap.parse_args(argv)
    try:
        app = create_web_app(
            args.runs_dir, open_data, hosts=allowed_hosts(args.port), default_run=args.run
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"App on port {args.port}: http://localhost:{args.port}/ "
        f"(API: http://localhost:{args.port}/api/docs; runs: {args.runs_dir})"
    )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
