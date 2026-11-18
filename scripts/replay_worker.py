"""One replay worker process (phase-5.md §5b). Started by the API (``POST /runs``), not by hand.

    uv run python scripts/replay_worker.py --run-dir runs/<run_id>

Reads ``launch.json`` in the run folder, runs the replay steered by its ``control.sqlite`` and
reports in it. Builds the data adapter and the LLM client here, so ``harness/`` imports neither.
The LLM backend comes from ``HARNESS_LLM_BACKEND`` (empty: the ``claude`` CLI on your
subscription). Refuses to run when ``ANTHROPIC_API_KEY`` is set (CLAUDE.md "Stack"). Logs go to
``worker.log`` in the run folder; it never prints credentials.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_static import git_commit  # noqa: E402

from harness.core.scenario_config import ScenarioConfig  # noqa: E402
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.data.interfaces import DataSource  # noqa: E402
from harness.llm.client import get_llm_client  # noqa: E402
from harness.runtime.worker import run_worker  # noqa: E402


def data_for(cfg: ScenarioConfig) -> DataSource:
    return FileStoreAdapter(cfg.dataset)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-dir", required=True, type=Path)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True), override=False)
    if os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is set; refusing to run (use HARNESS_ANTHROPIC_API_KEY).")
        return 2
    state = run_worker(
        args.run_dir,
        llm=get_llm_client(),
        data_for=data_for,
        git_commit=git_commit(Path(__file__).resolve().parents[1]),
    )
    print(f"worker finished: {state}")
    return 0 if state in ("finished", "stopped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
