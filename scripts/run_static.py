"""One static research run (phase-2.md §2d). `make run-static SCENARIO=... AS_OF=...`

    uv run python scripts/run_static.py --scenario scenarios/midterms_2026_synthetic.yaml \\
        --as-of 2026-10-15T00:00:00Z [--max-llm-calls 60] [--max-tokens N] [--runs-dir runs]

Writes ``runs/<run_id>/store.sqlite``, ``report.md`` and ``report.json``. Prints the run id, a
budget summary and the report path. Exits 1 if the report check fails, 2 on a usage error.

The LLM backend comes from ``HARNESS_LLM_BACKEND`` (empty: the ``claude`` CLI on your
subscription login) and concurrency from ``HARNESS_LLM_MAX_CONCURRENCY`` (default 2). Refuses to
run when ``ANTHROPIC_API_KEY`` is set (CLAUDE.md "Stack"). Never prints credentials.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from harness.agents.static_run import run_static
from harness.core.scenario_config import ScenarioConfig, ScenarioConfigError, load_scenario
from harness.core.timeutils import ensure_utc
from harness.data.filestore import FileStoreAdapter
from harness.llm.client import LLMClient, get_llm_client

DEFAULT_CONCURRENCY = 2


def parse_as_of(value: str) -> datetime:
    try:
        return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(
            f"--as-of must be an ISO 8601 time with a time zone, e.g. 2026-10-15T00:00:00Z ({exc})"
        ) from None


def config_hash(path: Path, overrides: Mapping[str, Any]) -> str:
    """sha256 of the scenario file, plus the overrides when there are any."""
    digest = sha256(path.read_bytes())
    if overrides:
        digest.update(json.dumps(dict(overrides), sort_keys=True).encode())
    return digest.hexdigest()


def git_commit(repo: Path) -> str | None:
    """HEAD commit, with "+dirty" when the working tree has changes; None outside git."""
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return head + ("+dirty" if dirty else "")


def with_overrides(cfg: ScenarioConfig, overrides: Mapping[str, Any]) -> ScenarioConfig:
    if not overrides:
        return cfg
    budget = cfg.scenario.budget.model_validate({**cfg.scenario.budget.model_dump(), **overrides})
    scenario = cfg.scenario.model_copy(update={"budget": budget})
    return ScenarioConfig(**{**cfg.__dict__, "scenario": scenario})


def main(
    argv: Sequence[str] | None = None,
    *,
    llm: LLMClient | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="One static research run.")
    parser.add_argument("--scenario", required=True, type=Path)
    parser.add_argument("--as-of", required=True, type=parse_as_of)
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"))
    parser.add_argument("--max-llm-calls", type=int, help="override max_llm_calls_per_run")
    parser.add_argument("--max-tokens", type=int, help="override max_tokens_per_run")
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
        concurrency = int(raw) if raw else DEFAULT_CONCURRENCY
        if concurrency < 1:
            raise ValueError
    except ValueError:
        parser.error("HARNESS_LLM_MAX_CONCURRENCY must be a positive whole number")

    overrides: dict[str, Any] = {}
    if args.max_llm_calls is not None:
        overrides["max_llm_calls_per_run"] = args.max_llm_calls
    if args.max_tokens is not None:
        overrides["max_tokens_per_run"] = args.max_tokens
    try:
        cfg = with_overrides(load_scenario(args.scenario, created_at=args.as_of), overrides)
    except (ScenarioConfigError, ValueError) as exc:
        parser.error(str(exc))

    now = datetime.now(UTC)
    run_id = f"run_{now:%Y%m%dT%H%M%SZ}_{uuid4().hex[:6]}"
    result = run_static(
        cfg,
        data=FileStoreAdapter(cfg.dataset),
        run_dir=args.runs_dir / run_id,
        run_id=run_id,
        llm=llm or get_llm_client(env),
        as_of=args.as_of,
        max_concurrency=concurrency,
        git_commit=git_commit(Path(__file__).resolve().parents[1]),
        config_hash=config_hash(args.scenario, overrides),
        overrides=overrides,
    )
    b = result.budget
    tokens = f"{b.tokens_in} in / {b.tokens_out} out"
    if b.tokens_unreported:
        tokens += f" ({b.tokens_unreported} calls reported no tokens)"
    print(f"run id: {result.run_id}")
    print(
        f"budget: {b.llm_calls} LLM calls of {cfg.scenario.budget.max_llm_calls_per_run}, "
        f"tokens {tokens}" + (f"; exhausted: {b.reason}" if b.reason else "")
    )
    print(f"report: {result.report_md}")
    if result.check.ok:
        print("report check: ok")
        return 0
    print("report check: FAILED")
    for problem in result.check.problems:
        print(f"  - {problem}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
