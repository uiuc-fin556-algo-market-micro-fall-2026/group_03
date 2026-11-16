"""ClaudeAPIClient with an injected fake SDK client: no network, no real key (phase-1.md §1d)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from harness.llm.claude_api import FALLBACK_BETA, ClaudeAPIClient
from harness.llm.client import (
    LLMAuthError,
    LLMBackendError,
    LLMClient,
    LLMTimeoutError,
    LLMUsageLimitError,
    Message,
    ToolSpec,
)

USER = [Message(role="user", content="hello")]
LOOKUP = ToolSpec(
    name="lookup",
    description="Look up an entity.",
    input_schema={"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
)
SENTINEL = "sentinel-value-that-must-never-appear"
REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def response(*blocks: Any, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        id="msg_1",
        model="claude-opus-5-5",
        stop_reason=stop_reason,
        content=list(blocks),
        usage=SimpleNamespace(
            input_tokens=20,
            cache_creation_input_tokens=None,
            cache_read_input_tokens=30,
            output_tokens=9,
        ),
        _request_id="req_1",
    )


def text(t: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=t)


class FakeSDK:
    """Mimics ``anthropic.Anthropic`` far enough for ``client.beta.messages.create``."""

    def __init__(self, *outputs: Any) -> None:
        self.outputs = list(outputs)
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        out = self.outputs.pop(0)
        if isinstance(out, BaseException):
            raise out
        return out


def test_text_completion_request_shape() -> None:
    sdk = FakeSDK(
        response(SimpleNamespace(type="thinking", thinking=""), text("hi "), text("there"))
    )
    client = ClaudeAPIClient(api_key="unused", sdk_client=sdk)
    assert isinstance(client, LLMClient)
    resp = client.complete("SYS", USER, max_tokens=500, metadata={"role": "planner"})
    assert resp.text == "hi there" and resp.tool_calls == []
    assert (resp.usage.input_tokens, resp.usage.output_tokens) == (50, 9)
    assert (resp.model, resp.stop_reason) == ("claude-opus-5-5", "end_turn")
    assert resp.raw == {"backend": "api", "id": "msg_1", "request_id": "req_1"}
    (call,) = sdk.calls
    assert call["model"] == "claude-opus-5-5" and call["max_tokens"] == 500
    assert call["system"] == "SYS"
    assert call["messages"] == [{"role": "user", "content": "hello"}]
    assert "tools" not in call and "tool_choice" not in call  # auto by default
    assert "temperature" not in call and "metadata" not in call and "thinking" not in call
    # server-side refusal fallback, on by default for this model
    assert call["betas"] == [FALLBACK_BETA] and call["fallbacks"] == "default"


def test_tool_calls() -> None:
    use = SimpleNamespace(type="tool_use", id="toolu_1", name="lookup", input={"id": "X"})
    sdk = FakeSDK(response(use, stop_reason="tool_use"))
    resp = ClaudeAPIClient(api_key="k", sdk_client=sdk).complete("s", USER, tools=[LOOKUP])
    assert resp.text is None
    assert [(c.id, c.name, c.arguments) for c in resp.tool_calls] == [
        ("toolu_1", "lookup", {"id": "X"})
    ]
    assert sdk.calls[0]["tools"] == [
        {"name": "lookup", "description": "Look up an entity.", "input_schema": LOOKUP.input_schema}
    ]


def test_options() -> None:
    sdk = FakeSDK(response(text("x")))
    client = ClaudeAPIClient(
        api_key="k", sdk_client=sdk, model="claude-sonnet-5-5", effort="low", fallbacks=False
    )
    client.complete("s", USER)
    call = sdk.calls[0]
    assert call["model"] == "claude-sonnet-5-5"
    assert call["output_config"] == {"effort": "low"}
    assert "fallbacks" not in call and "betas" not in call


def test_temperature_is_refused() -> None:
    sdk = FakeSDK()
    with pytest.raises(ValueError, match="temperature"):
        ClaudeAPIClient(api_key="k", sdk_client=sdk).complete("s", USER, temperature=0.0)
    assert sdk.calls == []


@pytest.mark.parametrize(
    ("exc", "error"),
    [
        (
            anthropic.AuthenticationError(
                "bad key", response=httpx2.Response(401, request=REQ), body=None
            ),
            LLMAuthError,
        ),
        (
            anthropic.PermissionDeniedError(
                "no", response=httpx2.Response(403, request=REQ), body=None
            ),
            LLMAuthError,
        ),
        (
            anthropic.RateLimitError(
                "slow down", response=httpx2.Response(429, request=REQ), body=None
            ),
            LLMUsageLimitError,
        ),
        (anthropic.APITimeoutError(request=REQ), LLMTimeoutError),
        (anthropic.APIConnectionError(request=REQ), LLMBackendError),
        (
            anthropic.InternalServerError(
                "oops", response=httpx2.Response(500, request=REQ), body=None
            ),
            LLMBackendError,
        ),
        (
            anthropic.BadRequestError("bad", response=httpx2.Response(400, request=REQ), body=None),
            LLMBackendError,
        ),
    ],
)
def test_sdk_errors_are_mapped(exc: Exception, error: type[Exception]) -> None:
    client = ClaudeAPIClient(api_key="k", sdk_client=FakeSDK(exc))
    with pytest.raises(error) as info:
        client.complete("s", USER)
    assert type(info.value) is error


def test_from_env_reads_only_the_harness_key(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[dict[str, Any]] = []

    def fake_anthropic(**kwargs: Any) -> FakeSDK:
        built.append(kwargs)
        return FakeSDK()

    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "wrong-key")
    ClaudeAPIClient.from_env({"HARNESS_ANTHROPIC_API_KEY": SENTINEL, "ANTHROPIC_API_KEY": "wrong"})
    assert built[0]["api_key"] == SENTINEL  # explicit: the SDK then ignores credential env vars


@pytest.mark.parametrize(
    "env", [{}, {"HARNESS_ANTHROPIC_API_KEY": "  "}, {"ANTHROPIC_API_KEY": "x"}]
)
def test_from_env_without_the_harness_key(env: dict[str, str]) -> None:
    with pytest.raises(LLMAuthError, match="HARNESS_ANTHROPIC_API_KEY is not set"):
        ClaudeAPIClient.from_env(env)


def test_repr_never_shows_the_key() -> None:
    client = ClaudeAPIClient(api_key=SENTINEL, sdk_client=FakeSDK())
    assert SENTINEL not in repr(client) and SENTINEL not in str(vars(client))
