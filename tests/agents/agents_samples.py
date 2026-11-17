"""Helpers for the agent tests (imported by bare name, like tests/data/fixture.py)."""

from __future__ import annotations

from typing import Any

from harness.llm.client import LLMResponse, ToolCall, Usage

_counter = {"n": 0}


def reply(*calls: tuple[str, dict[str, Any]], text: str | None = None) -> LLMResponse:
    """A scripted model turn: optional text plus tool calls (name, arguments)."""
    tool_calls = []
    for name, args in calls:
        _counter["n"] += 1
        tool_calls.append(ToolCall(id=f"call_{_counter['n']}", name=name, arguments=args))
    return LLMResponse(
        text=text,
        tool_calls=tool_calls,
        model="fake-model",
        usage=Usage(input_tokens=10, output_tokens=5),
    )


def done(summary: str = "finished") -> LLMResponse:
    return reply(("declare_done", {"summary": summary}))


def mini_scenario(tmp_path: Any, *, targets: list[str] | None = None, research: str = "") -> Any:
    """A ScenarioConfig on the committed mini fixture (fixed targets, or discovery if [])."""
    from tools_samples import AS_OF, FIXTURE, SCENARIO_ID

    from harness.core.scenario_config import load_scenario

    tickers = ["SYN_ENRG", "SYN_NUL1"] if targets is None else targets
    text = (
        f"id: {SCENARIO_ID}\n"
        "question: If X happens, what happens to Y?\n"
        f"dataset: {FIXTURE}\n"
        "drivers: [HOUSE_D, SENATE_D, GOV_XX]\n"
        f"targets: [{', '.join(tickers)}]\n" + research
    )
    path = tmp_path / "scenario.yaml"
    path.write_text(text)
    return load_scenario(path, created_at=AS_OF)
