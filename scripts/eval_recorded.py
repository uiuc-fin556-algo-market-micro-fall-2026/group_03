"""Evaluate replays on recorded data without ground truth (phase-7.md §7c): `real-eval.md`.

    uv run python scripts/eval_recorded.py --llm-run <run_id> --baseline-run <run_id>
        [--targets scenarios/<name>.targets.yaml] [--synthetic-run <run_id> ...]
        [--notes path.md] [--runs-dir runs]

Scores the LLM-orchestrator run and the RuleOrchestrator baseline side by side, using the rules
fixed in docs/decisions.md "7c freeze" (harness/eval/recorded.py). ``--targets`` defaults to the
scenario file's ``.targets.yaml`` companion. ``--synthetic-run`` adds a synthetic full-tier run
(its score.json) to the comparison. ``--notes`` adds a written findings section. Writes
``real-eval.md`` and ``real-eval.json`` into both run folders. No LLM call. Exit 0, or 2 on an
error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.eval.recorded import RecordedEvalError, evaluate, write_eval  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--llm-run", required=True)
    parser.add_argument("--baseline-run", required=True)
    parser.add_argument("--targets", type=Path)
    parser.add_argument("--synthetic-run", action="append", default=[])
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    args = parser.parse_args(argv)
    llm, base = args.runs_dir / args.llm_run, args.runs_dir / args.baseline_run
    try:
        targets = args.targets
        if targets is None:
            manifest = json.loads((llm / "run_manifest.json").read_text("utf-8"))
            targets = Path(manifest["scenario_path"]).with_suffix(".targets.yaml")
        result = evaluate(
            llm,
            base,
            targets,
            synthetic_runs=[args.runs_dir / r for r in args.synthetic_run],
        )
        notes = args.notes.read_text("utf-8") if args.notes else None
    except (RecordedEvalError, FileNotFoundError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    write_eval([llm, base], result, notes)
    for key in ("primary_1d", "all_1d"):
        for name in ("llm", "rule"):
            s = result["comparison"][key][name]
            c80, c95 = s["coverage_80"], s["coverage_95"]
            print(
                f"{key} {name}: coverage 80% {c80['hits']}/{c80['n']}, "
                f"95% {c95['hits']}/{c95['n']}; status {s['status']}"
            )
    print(f"wrote real-eval.md and real-eval.json in {llm} and {base}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
