"""Replay a scenario on recorded or synthetic data (phase-3.md §3e). `make replay ...`

    uv run python scripts/replay.py --scenario scenarios/midterms_2026_synthetic.yaml \\
        --start 2026-10-01T00:00:00Z --end 2026-10-15T00:00:00Z [--step 1h] [--orch rule|llm] \\
        [--edits edits.yaml] [--max-llm-calls N] [--max-tokens N] [--runs-dir runs] \\
        [--run-id ID] [--resume ID] [--dataset PATH] [--from-run ID] [--stop-on-budget]

Writes ``runs/<run_id>/store.sqlite``, ``changelog.md``, ``run_manifest.json`` and
``checkpoints/``. ``--resume <run_id>`` continues that run from its last checkpoint (same scenario,
window, step and orchestrator). Prints the run id, the days, any degraded days, the LLM usage and
the paths. Exits 2 on a usage error.

``--dataset PATH`` reads that dataset folder instead of the scenario's ``dataset`` (recorded in
the manifest; a resume uses it again). ``--from-run <run_id>`` forks a new run from that run's
latest day checkpoint with a new ``--end`` (and ``--orch``): the parent's work (for example an
opening research pass) is reused and the parent is left unchanged. In a fork, ``--max-llm-calls``
and ``--max-tokens`` (or the scenario's run caps) apply to the fork's own calls, on top of what
the parent spent. ``--start`` is taken from the parent's (or a resumed run's) manifest. A fork
may use another scenario file with the same id (7c v2.1): the manifest records the fork's own
file, config hash and commit (the parent's under ``forked_from``), and every target is
re-aggregated once at the fork point under the new file.

``--stop-on-budget`` stops the replay (exit 3) at the first event after a run or day cap is
reached, instead of going on with the rule orchestrator and no LLM roles. Raise the cap and
``--resume``: the run restarts from its last day checkpoint, redoing the partial day.

The LLM backend comes from ``HARNESS_LLM_BACKEND`` (empty: the ``claude`` CLI on your
subscription login) and concurrency from ``HARNESS_LLM_MAX_CONCURRENCY`` (default 1 here, so a
replay is deterministic with fake or rule components). Refuses to run when ``ANTHROPIC_API_KEY``
is set (CLAUDE.md "Stack"). Never prints credentials.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_static import config_hash, git_commit, parse_as_of, with_overrides  # noqa: E402

from harness.core.scenario_config import ScenarioConfigError, load_scenario  # noqa: E402
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.llm.client import LLMClient, get_llm_client  # noqa: E402
from harness.runtime.replay import (  # noqa: E402
    ReplayBudgetReached,
    ReplayError,
    ReplayRunner,
    ReplaySettings,
    fork_run,
)

_STEP = re.compile(r"^(\d+)([smhd])$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def parse_step(value: str) -> timedelta:
    m = _STEP.match(value.strip())
    if not m or int(m[1]) == 0:
        raise argparse.ArgumentTypeError(
            f"--step must be a positive number with a unit s, m, h or d, like 1h ({value!r})"
        )
    return timedelta(**{_UNITS[m[2]]: int(m[1])})


def _new_id() -> str:
    return f"replay_{datetime.now(UTC):%Y%m%dT%H%M%SZ}_{uuid4().hex[:6]}"


def main(
    argv: Sequence[str] | None = None,
    *,
    llm: LLMClient | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Replay a scenario through the event loop.")
    parser.add_argument("--scenario", required=True, type=Path)
    parser.add_argument("--start", type=parse_as_of, help="required for a new run")
    parser.add_argument("--end", required=True, type=parse_as_of)
    parser.add_argument("--step", type=parse_step, default=timedelta(hours=1))
    parser.add_argument("--orch", choices=("rule", "llm"), default="rule")
    parser.add_argument("--edits", type=Path, help="user-edit script (YAML)")
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--run-id", help="run id for a new run (default: generated)")
    parser.add_argument("--resume", metavar="RUN_ID", help="continue this run from its checkpoint")
    parser.add_argument("--max-llm-calls", type=int, help="override max_llm_calls_per_run")
    parser.add_argument("--max-tokens", type=int, help="override max_tokens_per_run")
    parser.add_argument("--dataset", type=Path, help="dataset folder (default: the scenario's)")
    parser.add_argument("--from-run", metavar="RUN_ID", help="fork from this run's checkpoint")
    parser.add_argument(
        "--stop-on-budget",
        action="store_true",
        help="stop (exit 3) when a run or day cap is reached instead of degrading to rules",
    )
    args = parser.parse_args(argv)

    if env is None:
        from dotenv import find_dotenv, load_dotenv

        load_dotenv(find_dotenv(usecwd=True), override=False)
        env = os.environ
    if llm is None and env.get("ANTHROPIC_API_KEY"):
        parser.error(
            "ANTHROPIC_API_KEY is set. Remove it (use HARNESS_ANTHROPIC_API_KEY for the api "
            "backend), open a new terminal, and try again."
        )
    raw = env.get("HARNESS_LLM_MAX_CONCURRENCY", "").strip()
    try:
        concurrency = int(raw) if raw else 1
        if concurrency < 1:
            raise ValueError
    except ValueError:
        parser.error("HARNESS_LLM_MAX_CONCURRENCY must be a positive whole number")
    if args.resume and args.run_id and args.resume != args.run_id:
        parser.error("--run-id and --resume name different runs")
    if args.edits is not None and not args.edits.is_file():
        parser.error(f"--edits: no such file {args.edits}")
    if args.resume and args.from_run:
        parser.error("--resume and --from-run cannot be combined")
    earlier: dict[str, Any] | None = None  # the manifest of the resumed run or the parent
    named = args.resume or args.from_run
    if named:
        path = args.runs_dir / named / "run_manifest.json"
        if not path.is_file():
            parser.error(f"no run_manifest.json in {args.runs_dir / named}")
        earlier = json.loads(path.read_text(encoding="utf-8"))
        assert earlier is not None
        start = parse_as_of(earlier["start"])
        if args.start is not None and args.start != start:
            parser.error(f"--start differs from the run's start {earlier['start']}")
        args.start = start
    elif args.start is None:
        parser.error("--start is required for a new run")
    dataset = args.dataset or (
        Path(earlier["dataset_path"]) if earlier and earlier.get("dataset_path") else None
    )

    overrides: dict[str, Any] = {}
    if args.max_llm_calls is not None:
        overrides["max_llm_calls_per_run"] = args.max_llm_calls
    if args.max_tokens is not None:
        overrides["max_tokens_per_run"] = args.max_tokens
    name = args.resume or args.run_id or _new_id()
    run_dir = args.runs_dir / name
    try:
        cfg = with_overrides(load_scenario(args.scenario, created_at=args.start), overrides)
        settings = ReplaySettings(
            start=args.start,
            end=args.end,
            step=args.step,
            orchestrator=args.orch,
            edits=args.edits,
            max_concurrency=concurrency,
            stop_on_budget=args.stop_on_budget,
        )
        if earlier is not None and earlier.get("scenario_id") != cfg.scenario.id:
            raise ValueError(
                f"the run used scenario {earlier.get('scenario_id')}, not {cfg.scenario.id}"
            )
        if args.from_run:  # last, so a usage error leaves no folder behind
            earlier = fork_run(
                args.runs_dir / args.from_run, run_dir, end=args.end, orchestrator=args.orch
            )
    except (ScenarioConfigError, ReplayError, ValueError) as exc:
        parser.error(str(exc))
    # A resume or a fork continues the run stored under its (first) run id.
    run_id = earlier["run_id"] if earlier is not None else name
    # In a fork (and when resuming one), the run caps apply to the fork's own calls.
    parent_used: dict[str, Any] = (earlier or {}).get("forked_from") or {
        "llm_calls": 0,
        "tokens": 0,
    }
    if parent_used["llm_calls"] or parent_used["tokens"]:
        b = cfg.scenario.budget
        cfg = with_overrides(
            cfg,
            {
                "max_llm_calls_per_run": b.max_llm_calls_per_run + parent_used["llm_calls"],
                "max_tokens_per_run": b.max_tokens_per_run + parent_used["tokens"],
            },
        )
    runner = ReplayRunner(
        cfg,
        data=FileStoreAdapter(dataset or cfg.dataset),
        llm=llm or get_llm_client(env),
        run_dir=run_dir,
        run_id=run_id,
        settings=settings,
        git_commit=git_commit(Path(__file__).resolve().parents[1]),
        config_hash=config_hash(args.scenario, overrides),
        dataset_path=dataset,
    )
    try:
        result = runner.run(resume=bool(args.resume or args.from_run))
    except ReplayError as exc:
        parser.error(str(exc))
    except ReplayBudgetReached as exc:
        print(f"run id: {run_dir.name}")
        print(f"stopped: {exc}", file=sys.stderr)
        if exc.resumable:
            print(
                f"raise the cap (--max-llm-calls / --max-tokens or the scenario) and run again "
                f"with --resume {run_dir.name}",
                file=sys.stderr,
            )
        return 3
    u = cfg.scenario.budget
    print(
        f"run id: {run_dir.name}" + (f" (store run id {run_id})" if run_id != run_dir.name else "")
    )
    if earlier is not None and earlier.get("forked_from"):
        print(
            f"forked from {parent_used['run']}: {parent_used['llm_calls']} calls, "
            f"{parent_used['tokens']} tokens spent there (included in the totals below)"
        )
    print(f"days: {len(result.days)} ({result.days[0].day} to {result.days[-1].day})")
    print(f"degraded days: {', '.join(result.degraded_days) or 'none'}")
    print(
        f"LLM: {result.llm_calls} calls of {u.max_llm_calls_per_run}, "
        f"{result.tokens} tokens of {u.max_tokens_per_run}"
    )
    print(f"changelog: {result.run_dir / 'changelog.md'}")
    print(f"manifest: {result.run_dir / 'run_manifest.json'}")
    print(f"store digest: {result.digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
