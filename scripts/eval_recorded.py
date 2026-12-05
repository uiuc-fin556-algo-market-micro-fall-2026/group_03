"""Evaluate replays on recorded data without ground truth (phase-7.md §7c): `real-eval.md`.

    uv run python scripts/eval_recorded.py --llm-run <run_id> --baseline-run <run_id>
        [--targets scenarios/<name>.targets.yaml] [--synthetic-run <run_id> ...]
        [--notes path.md] [--runs-dir runs]
    uv run python scripts/eval_recorded.py --llm-run <run_id> --compare-run <run_id>
        [--llm-state-at <UTC time>] [--llm-label ..] [--compare-label ..] [--title ..]
        [--also-run <run_id>,<label>[,<UTC time>] ...] [--changes-from <UTC time>] [...]
        [--sealed-results <file name> [--contracts <path>]] [--split-from <UTC time>]

Scores the LLM-orchestrator run and the RuleOrchestrator baseline side by side, using the rules
fixed in docs/decisions.md "7c freeze" (harness/eval/recorded.py). ``--targets`` defaults to the
scenario file's ``.targets.yaml`` companion. ``--synthetic-run`` adds a synthetic full-tier run
(its score.json) to the comparison. ``--notes`` adds a written findings section. Writes
error. No LLM call. Exit 0, or 2 on an
error.

``--compare-run`` puts another LLM run in the second column instead of the rule baseline (for
example v2.1 beside v1); the report is then written only into ``--llm-run``'s folder, so the
compared run's own report is left alone. ``--llm-state-at`` reads ``--llm-run`` at that time
instead of the clear time, for a run that stopped before it and whose state there was accepted as
its result; the clear time then comes from the second run. ``--also-run`` adds a column for
another run (read at its own state time when one is given), under the same clear time and rules.
``--changes-from`` adds how each of ``--llm-run``'s forecasts changed from that time to the time
it is read at, split into research and odds.

``--sealed-results`` (7c v3) names the sealed results file of the drivers the dataset leaves
unresolved (a bare file name; only the evaluation's access path reads it); ``--contracts`` maps
its tickers to contract ids (default: ``--llm-run``'s scenario's ``.contracts.yaml``).
``--split-from`` adds where each of ``--llm-run``'s forecasts comes from by driver group (the
realized row, the unconditional forecast, and its change from that time).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.eval.recorded import (  # noqa: E402
    RecordedEvalError,
    evaluate,
    sealed_outcomes,
    write_eval,
)
from harness.eval.records import parse_time  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--llm-run", required=True)
    second = parser.add_mutually_exclusive_group(required=True)
    second.add_argument("--baseline-run")
    second.add_argument("--compare-run")
    parser.add_argument("--llm-state-at")
    parser.add_argument("--llm-label", default="LLM run")
    parser.add_argument("--compare-label", default="Compared run")
    parser.add_argument("--title")
    parser.add_argument("--also-run", action="append", default=[])
    parser.add_argument("--changes-from")
    parser.add_argument("--targets", type=Path)
    parser.add_argument("--sealed-results")
    parser.add_argument("--contracts", type=Path)
    parser.add_argument("--split-from")
    parser.add_argument("--synthetic-run", action="append", default=[])
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    args = parser.parse_args(argv)
    llm = args.runs_dir / args.llm_run
    base = args.runs_dir / (args.baseline_run or args.compare_run)
    labels = None
    if args.compare_run:
        labels = {
            "llm": args.llm_label,
            "rule": args.compare_label,
            "llm_col": args.llm_label,
            "rule_col": args.compare_label,
            "llm_short": args.llm_label,
            "rule_short": args.compare_label,
        }
        if args.title:
            labels["title"] = args.title
    try:
        state_at = parse_time(args.llm_state_at) if args.llm_state_at else None
        extra = []
        for i, spec in enumerate(args.also_run, start=1):
            parts = [x.strip() for x in spec.split(",")]
            if len(parts) not in (2, 3) or not all(parts):
                raise ValueError(f"--also-run {spec!r}: want <run_id>,<label>[,<UTC time>]")
            key = f"also_{i}"
            at = parse_time(parts[2]) if len(parts) == 3 else None
            extra.append((key, args.runs_dir / parts[0], at))
            labels = labels or {}
            labels |= {key: parts[1], f"{key}_col": parts[1], f"{key}_short": parts[1]}
        changes_from = parse_time(args.changes_from) if args.changes_from else None

        def scenario_file(suffix: str) -> Path:
            manifest = json.loads((llm / "run_manifest.json").read_text("utf-8"))
            return Path(manifest["scenario_path"]).with_suffix(suffix)

        targets = args.targets or scenario_file(".targets.yaml")
        outcomes = None
        if args.sealed_results:
            contracts = args.contracts or scenario_file(".contracts.yaml")
            outcomes = sealed_outcomes(args.sealed_results, contracts)
        split_from = parse_time(args.split_from) if args.split_from else None
        result = evaluate(
            llm,
            base,
            targets,
            synthetic_runs=[args.runs_dir / r for r in args.synthetic_run],
            llm_state_at=state_at,
            labels=labels,
            extra_runs=extra,
            changes_from=changes_from,
            outcomes=outcomes,
            split_from=split_from,
        )
        notes = args.notes.read_text("utf-8") if args.notes else None
    except (RecordedEvalError, FileNotFoundError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out_dirs = [llm] if args.compare_run else [llm, base]
    write_eval(out_dirs, result, notes)
    for key in ("primary_1d", "all_1d"):
        for name in ("llm", "rule"):
            s = result["comparison"][key][name]
            c80, c95 = s["coverage_80"], s["coverage_95"]
            print(
                f"{key} {name}: coverage 80% {c80['hits']}/{c80['n']}, "
                f"95% {c95['hits']}/{c95['n']}; status {s['status']}"
            )
    print(f"wrote real-eval.md and real-eval.json in {' and '.join(map(str, out_dirs))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
