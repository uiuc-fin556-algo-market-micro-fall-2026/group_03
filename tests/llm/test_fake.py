"""FakeLLM and the shared LLM types (phase-1.md §1d). Every harness test uses FakeLLM."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from harness.llm.client import (
    FakeLLM,
    FakeLLMScriptExhausted,
    LLMClient,
    LLMRequest,
    LLMResponse,
    LLMResponseFormatError,
    Message,
    ToolCall,
    ToolSpec,
    Usage,
)

USER = [Message(role="user", content="hi")]
LOOKUP = ToolSpec(
    name="lookup",
    description="Look up an entity.",
    input_schema={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
)


def test_queue_returns_responses_in_order_and_records_calls() -> None:
    llm = FakeLLM(
        [
            "first",
            LLMResponse(text="second", model="m", usage=Usage(input_tokens=3, output_tokens=4)),
        ]
    )
    assert isinstance(llm, LLMClient)
    a = llm.complete("sys", USER, max_tokens=10, metadata={"role": "planner"})
    b = llm.complete("sys2", [*USER, Message(role="assistant", content="x")], temperature=0.3)
    assert (a.text, a.model, a.usage) == ("first", "fake", Usage(input_tokens=0, output_tokens=0))
    assert (b.text, b.usage.input_tokens, b.usage.output_tokens) == ("second", 3, 4)
    assert [c.system for c in llm.calls] == ["sys", "sys2"]
    assert llm.calls[0].max_tokens == 10 and llm.calls[0].metadata == {"role": "planner"}
    assert llm.calls[1].temperature == 0.3  # the fake records it; real backends refuse it


def test_script_exhausted_raises() -> None:
    llm = FakeLLM(["only"])
    llm.complete("s", USER)
    with pytest.raises(FakeLLMScriptExhausted, match="no scripted response left"):
        llm.complete("s", USER)
    assert len(llm.calls) == 2  # the failing call is still recorded


def test_function_script_sees_the_request() -> None:
    def reply(req: LLMRequest) -> str:
        return f"{req.system}:{req.messages[-1].content}"

    llm = FakeLLM(reply)
    assert llm.complete("echo", USER).text == "echo:hi"
    assert llm.complete("echo", [Message(role="user", content="again")]).text == "echo:again"


def test_tool_calls_must_name_an_offered_tool() -> None:
    call = ToolCall(id="c1", name="lookup", arguments={"id": "x"})
    ok = FakeLLM([LLMResponse(tool_calls=[call], model="fake")])
    resp = ok.complete("s", USER, tools=[LOOKUP])
    assert resp.tool_calls == [call] and resp.text is None
    assert ok.calls[0].tools == [LOOKUP]
    bad = FakeLLM([LLMResponse(tool_calls=[call], model="fake")])
    with pytest.raises(LLMResponseFormatError, match="lookup"):
        bad.complete("s", USER)  # no tools offered


@pytest.mark.parametrize(
    ("messages", "kwargs", "match"),
    [
        ([], {}, "at least one message"),
        ([Message(role="assistant", content="x")], {}, "first message"),
        (USER, {"max_tokens": 0}, "max_tokens"),
    ],
)
def test_bad_requests_rejected(messages: list[Message], kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        FakeLLM(["x"]).complete("s", messages, **kwargs)


def test_types_are_strict_and_frozen() -> None:
    with pytest.raises(ValidationError):
        Message(role="system", content="x")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        Message(role="user", content="")
    with pytest.raises(ValidationError):
        ToolSpec(name="has space", description="d", input_schema={"type": "object"})
    with pytest.raises(ValidationError):
        LLMResponse(model="m")  # neither text nor tool calls
    resp = LLMResponse(text="t", model="m")
    with pytest.raises(ValidationError):
        resp.text = "changed"  # type: ignore[misc]


def test_usage_adds_and_keeps_unknown_as_none() -> None:
    assert Usage(input_tokens=1, output_tokens=2) + Usage(input_tokens=3, output_tokens=4) == Usage(
        input_tokens=4, output_tokens=6
    )
    assert Usage(input_tokens=1, output_tokens=None) + Usage(
        input_tokens=2, output_tokens=5
    ) == Usage(input_tokens=3, output_tokens=None)  # unknown stays unknown
    assert Usage().input_tokens is None
