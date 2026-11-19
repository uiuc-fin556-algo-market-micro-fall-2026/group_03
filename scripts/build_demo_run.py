"""Build the demo run for `scripts/demo.sh`: the scripted replay of the committed mini fixture.

    uv run python scripts/build_demo_run.py [--out runs/demo/api_test] [--force]

The same replay the API tests use (tests/api/api_run.py): the synthetic mini dataset, the
`mini_api.yaml` scenario, the rule orchestrator and a scripted fake LLM. **No LLM calls, no
network, no `.env` needed**; about a minute. Reuses an existing run unless `--force`. Writes only
under `runs/` (git-ignored).
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests" / "api"), str(ROOT)]

from api_run import api_replay  # noqa: E402  (adds the scripted-LLM helpers to the path)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "runs" / "demo" / "api_test")
    ap.add_argument("--force", action="store_true", help="rebuild even if the run exists")
    args = ap.parse_args(argv)
    out: Path = args.out.resolve()
    if (out / "store.sqlite").is_file() and not args.force:
        print(f"demo run: reusing {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
        return 0
    if not out.is_relative_to(ROOT / "runs"):
        print("refusing to write outside runs/", file=sys.stderr)
        return 2
    if out.exists():
        shutil.rmtree(out)
    edits = out.parent / f"{out.name}_edits.yaml"
    if edits.exists():
        edits.unlink()
    print("demo run: building the scripted replay of the mini fixture (no LLM calls)…")
    api_replay(out)
    print(f"demo run: written to {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
