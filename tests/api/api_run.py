"""The scripted replay behind the API tests (phase-5.md "Tests": a store from a phase 3 replay).

``tests/fixtures/scenarios/mini_api.yaml`` (Bayesian aggregation, Monte Carlo shape, verifier panel)
on the committed mini fixture, rule orchestrator, research roles from the phase-2 FakeLLM script,
the reasoning reviewer passing everything. It starts at 2026-11-03T06:00Z, after the two stance
documents are published, so the setup pass writes claims and the analysts' estimates (with an
earlier start the claims are refused at point-in-time and every forecast stays pending). One
user edit at 06:30. Never reads truth/.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "agents"))
sys.path.insert(0, str(ROOT / "tests" / "tools"))

from scripted import ScriptedLLM  # noqa: E402

from harness.core.scenario_config import ScenarioConfig, load_scenario  # noqa: E402
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse, ToolCall, Usage  # noqa: E402
from harness.runtime.replay import (  # noqa: E402
    ReplayResult,
    ReplayRunner,
    ReplaySettings,
    StepControl,
)

SCENARIO = ROOT / "tests" / "fixtures" / "scenarios" / "mini_api.yaml"
LOCAL = "http://localhost:8000"  # the API answers only for localhost:8000 / 127.0.0.1:8000
SCENARIO_ID = "scn_mini_api"
RUN_ID = "api_test"
START = datetime(2026, 11, 3, 6, tzinfo=UTC)
END = datetime(2026, 11, 4, 21, tzinfo=UTC)
EDITS = """\
- at: "2026-11-03T06:30:00Z"
  edit: {description: also look at the governor race, changes: {}}
"""


def config(**analysis: Any) -> ScenarioConfig:
    cfg = load_scenario(SCENARIO, created_at=START)
    if analysis:
        cfg = replace(cfg, analysis=cfg.analysis.model_copy(update=analysis))
    return cfg


# Every reply carries these in its free text and its backend details, which the harness never
# stores; the privacy test checks that no API response contains them (phase 5a).
RAW_TEXT_SENTINEL = "RAWREPLY-7f3a9c-never-in-the-api"
RAW_DETAIL_SENTINEL = "RAWDETAIL-2b8e1d-never-in-the-api"


def llm() -> FakeLLM:
    roles = ScriptedLLM("mini_synthetic.yaml")

    def answer(req: LLMRequest) -> LLMResponse:
        if req.metadata.get("role") == "reasoning_reviewer":
            resp = LLMResponse(
                tool_calls=[ToolCall(id="v", name="submit_verdict", arguments={"verdict": "pass"})],
                model="fake",
                usage=Usage(input_tokens=20, output_tokens=5),
            )
        else:
            assert req.metadata.get("role") != "orchestrator", "the rule replay calls none"
            resp = roles(req)
        return resp.model_copy(
            update={"text": RAW_TEXT_SENTINEL, "raw": {"detail": RAW_DETAIL_SENTINEL}}
        )

    return FakeLLM(answer)


def api_replay(
    run_dir: Path,
    *,
    cfg: ScenarioConfig | None = None,
    end: datetime = END,
    control: StepControl | None = None,
) -> ReplayResult:
    """Replay into ``run_dir`` (``<runs root>/<run id>``); returns the runner's result."""
    cfg = cfg or config()
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    edits = run_dir.parent / f"{run_dir.name}_edits.yaml"
    edits.write_text(EDITS, encoding="utf-8")
    runner = ReplayRunner(
        cfg,
        data=FileStoreAdapter(ROOT / cfg.dataset),
        llm=llm(),
        run_dir=run_dir,
        run_id=run_dir.name,
        settings=ReplaySettings(start=START, end=end, orchestrator="rule", edits=edits),
        git_commit="0" * 40,
        control=control,
    )
    return runner.run()
