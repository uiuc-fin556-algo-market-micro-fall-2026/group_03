"""Score a finished replay against its dataset's synthetic truth (phase-4.md §4e): `make score`.

    uv run python scripts/score.py --run <run_id> [--runs-dir runs] [--dataset path]

Full-system tier. Reads ``runs/<run_id>/run_manifest.json`` and ``store.sqlite`` and the dataset
the run used (``dataset_path`` in the manifest, else the scenario's ``dataset``; ``--dataset``
overrides), checks that the dataset is the one the run recorded, and writes
``runs/<run_id>/score.json`` and ``score.md``. No LLM call. Prints the four checks. Exits 0 when
all pass, 1 when any fails, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.eval.full_tier import ScoreError, score_and_write  # noqa: E402
from harness.eval.truth_access import TruthMismatch  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", required=True, help="run id under --runs-dir")
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--dataset", type=Path, help="override the dataset path")
    args = parser.parse_args(argv)
    run_dir = args.runs_dir / args.run
    try:
        score = score_and_write(run_dir, dataset=args.dataset)
    except (ScoreError, TruthMismatch, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for name, c in score["checks"].items():
        verdict = "PASS" if c["passed"] else "FAIL"
        if c.get("judged") is False:
            verdict += " (not judged: too few intervals)"
        print(f"{name}: {verdict}")
    print(f"overall: {'PASS' if score['passed'] else 'FAIL'}")
    print(f"wrote {run_dir / 'score.md'} and {run_dir / 'score.json'}")
    return 0 if score["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
