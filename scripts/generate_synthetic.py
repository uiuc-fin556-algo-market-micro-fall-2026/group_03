r"""Generate a synthetic dataset in the canonical format (phase-1.md §1c).

    make synth    # --config midterms_v1 --out data/synthetic/midterms_v1
    make synth SEED=101   # --seed 101 --out data/synthetic/midterms_v1_s101
    uv run python scripts/generate_synthetic.py \
        --config mini --out tests/fixtures/mini_dataset --overwrite

``--overwrite`` replaces an existing dataset folder (one with a ``manifest.json``); it never deletes
a folder that does not look like a dataset.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

from harness.data.schema import MANIFEST_PATH
from harness.synthetic.config import with_seed
from harness.synthetic.configs import CONFIGS
from harness.synthetic.generator import generate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, choices=sorted(CONFIGS))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--overwrite", action="store_true", help="replace an existing dataset folder"
    )
    parser.add_argument(
        "--seed", type=int, help="replace the config's seed (phase 4e: one dataset per seed)"
    )
    args = parser.parse_args(argv)
    if args.seed is not None and args.seed < 0:
        print("error: --seed must be a non-negative whole number", file=sys.stderr)
        return 2

    out: Path = args.out
    if out.exists() and any(out.iterdir()):
        if not args.overwrite:
            print(
                f"error: {out} is not empty (use --overwrite to replace a dataset)", file=sys.stderr
            )
            return 2
        if not (out / MANIFEST_PATH).is_file():
            print(f"error: {out} has no {MANIFEST_PATH}; refusing to delete it", file=sys.stderr)
            return 2
        shutil.rmtree(out)

    config = CONFIGS[args.config]
    if args.seed is not None:
        config = with_seed(config, args.seed)
    started = time.perf_counter()
    generate(config, out)
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    elapsed = time.perf_counter() - started
    print(
        f"wrote {config.name} (seed {config.seed}) to {out}: {size / 1024:.0f} KB in {elapsed:.1f}s"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
