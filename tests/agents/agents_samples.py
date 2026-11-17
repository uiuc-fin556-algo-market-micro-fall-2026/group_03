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
