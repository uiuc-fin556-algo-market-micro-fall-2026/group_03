"""Math-tier evaluation (phase-4.md §4e): `make score-math SEEDS=20`, `make eval`.

    uv run python scripts/score_math.py --seeds 20 [--config midterms_v1] \\
        [--scenario scenarios/midterms_2026_synthetic.yaml] [--data-root data/synthetic/eval] \\
        [--workers N] [--runs-dir runs]

No LLM. Generates seeds 0..N-1 of the generator config (into ``--data-root``, git-ignored;
reused when already there), runs detector -> attributor -> code-only review -> Bayesian combine
on each, scores the result against the sealed truth (read only by ``harness.eval``), and writes
``runs/eval_math_<time>/score.json`` and ``score.md``. Prints the four checks. Exits 0 when all
pass, 1 when any fails, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

# One BLAS thread per worker process: the seeds already run in parallel, and numpy's own threads
# would oversubscribe the cores. Set before numpy is imported; an explicit setting wins.
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_static import git_commit  # noqa: E402

from harness.eval.math_tier import MathTierSettings  # noqa: E402
from harness.eval.report import score_math_tier  # noqa: E402
from harness.synthetic.configs import CONFIGS  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, required=True, help="score seeds 0..N-1")
    parser.add_argument("--first-seed", type=int, default=0)
    parser.add_argument("--config", default="midterms_v1", choices=sorted(CONFIGS))
    parser.add_argument(
        "--scenario", type=Path, default=Path("scenarios/midterms_2026_synthetic.yaml")
    )
    parser.add_argument("--data-root", type=Path, default=Path("data/synthetic/eval"))
    parser.add_argument("--workers", type=int, default=None, help="default: cores, at most seeds")
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument(
        "--calibration", action="store_true", help="add the session 4f interval diagnostics"
    )
    args = parser.parse_args(argv)
    if args.seeds < 1 or args.first_seed < 0:
        print("error: --seeds must be >= 1 and --first-seed >= 0", file=sys.stderr)
        return 2
    if not args.scenario.is_file():
        print(f"error: no scenario file {args.scenario}", file=sys.stderr)
        return 2
    workers = args.workers or min(os.cpu_count() or 1, args.seeds)
    seeds = tuple(range(args.first_seed, args.first_seed + args.seeds))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    run_dir = args.runs_dir / f"eval_math_{stamp}_{args.config}"
    settings = MathTierSettings(
        config=CONFIGS[args.config],
        scenario=args.scenario,
        seeds=seeds,
        data_root=args.data_root,
        workers=workers,
        calibration=args.calibration,
    )
    score = score_math_tier(settings, run_dir, git_commit=git_commit(Path.cwd()))
    for name, c in score["checks"].items():
        print(f"{name}: {'PASS' if c['passed'] else 'FAIL'}")
    print(f"overall: {'PASS' if score['passed'] else 'FAIL'}")
    print(f"wrote {run_dir / 'score.md'} and {run_dir / 'score.json'}")
    return 0 if score["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
