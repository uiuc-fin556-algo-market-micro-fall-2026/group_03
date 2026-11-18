"""Serve the read API over the runs folder (phase-5.md §5a). `make api`

    uv run python scripts/api.py [--runs-dir runs] [--host 0.0.0.0] [--port 8000]

Binds 0.0.0.0 inside the container so the published port reaches it; the container publishes it
on the host's 127.0.0.1 only (SETUP.md), so it is never reachable from other machines. Builds the
file-store adapter for each run's dataset here, so ``harness/api`` never imports an adapter.
Read-only: it never writes to a run store. Prints no environment values.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from harness.api.app import create_app
from harness.api.security import allowed_hosts
from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import DataSource


def open_data(dataset: Path) -> DataSource:
    return FileStoreAdapter(dataset)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs-dir", type=Path, default=Path("runs"))
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    app = create_app(args.runs_dir, open_data, hosts=allowed_hosts(args.port))
    print(f"API on port {args.port}: http://localhost:{args.port}/docs (runs: {args.runs_dir})")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
