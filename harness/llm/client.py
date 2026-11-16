"""The one entry point for LLM calls in the harness (CLAUDE.md rule 6; phase-1.md §1d).

Everything above this package talks to an :class:`LLMClient` and gets an :class:`LLMResponse`
back; it never knows which backend answered. Backends:

- :class:`FakeLLM` (this module): scripted responses for tests. Tests always use it.
- ``ClaudeCLIClient`` (:mod:`harness.llm.claude_cli`): the default real backend, the ``claude`` CLI
  in headless mode on the user's Claude subscription.
- ``ClaudeAPIClient`` (:mod:`harness.llm.claude_api`): optional, the Anthropic API, keyed by
  ``HARNESS_ANTHROPIC_API_KEY`` only.

:func:`get_llm_client` picks one from ``HARNESS_LLM_BACKEND`` (``cli`` when empty or unset,
``api`` or ``fake``).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Literal, Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_MAX_TOKENS = 16_000
BACKENDS = ("cli", "api", "fake")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


# ------------------------------------------------------------------ request and response types


class Message(_Frozen):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1)


class ToolSpec(_Frozen):
    """A tool the model may call. ``input_schema`` is a JSON Schema object."""

    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    description: str = Field(min_length=1)
    input_schema: dict[str, Any]


class ToolCall(_Frozen):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    arguments: dict[str, Any]


class Usage(_Frozen):
    """Token usage. ``None`` means the backend did not report it (not zero)."""

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)

    def __add__(self, other: Usage) -> Usage:
        def add(a: int | None, b: int | None) -> int | None:
            return None if a is None or b is None else a + b

        return Usage(
            input_tokens=add(self.input_tokens, other.input_tokens),
            output_tokens=add(self.output_tokens, other.output_tokens),
        )


class LLMResponse(_Frozen):
    """What every backend returns. Exactly what a caller may rely on, whoever answered."""

    text: str | None = None
    tool_calls: list[ToolCall] = []
    usage: Usage = Usage()
    model: str
    # ASSUMPTION: not in the spec's field list; needed to tell a refusal or a truncated reply
    # from a normal one (docs/decisions.md "LLM client details").
    stop_reason: str | None = None
    raw: dict[str, Any] = {}  # backend-specific details, for logs only

    @model_validator(mode="after")
    def _has_content(self) -> Self:
        if self.text is None and not self.tool_calls:
            raise ValueError("a response needs text or at least one tool call")
        return self


class LLMRequest(_Frozen):
    """One ``complete`` call, as recorded by :class:`FakeLLM` and passed to scripts."""

    system: str
    messages: list[Message]
    tools: list[ToolSpec] | None
    max_tokens: int
    temperature: float | None
    metadata: dict[str, Any]


# ------------------------------------------------------------------ errors


class LLMError(Exception):
    """Base class of every error an LLM backend raises."""


class LLMUsageLimitError(LLMError):
    """The subscription or API usage/rate limit is reached. Callers should pause, not crash."""


class LLMAuthError(LLMError):
    """Not logged in (CLI) or no / invalid API key (API)."""


class LLMTimeoutError(LLMError):
    """The call took longer than the configured timeout."""


class LLMResponseFormatError(LLMError):
    """The model's reply could not be parsed into an :class:`LLMResponse` (after any retry)."""


class LLMBackendError(LLMError):
    """Any other backend failure."""


class FakeLLMScriptExhausted(LLMError):
    """A :class:`FakeLLM` was called more times than its script allows."""


# ------------------------------------------------------------------ the protocol


@runtime_checkable
class LLMClient(Protocol):
    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
        *,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> LLMResponse: ...


def make_request(
    system: str,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec] | None,
    max_tokens: int,
    temperature: float | None,
    metadata: Mapping[str, Any] | None,
) -> LLMRequest:
    """Validate the arguments of ``complete`` (shared by every backend)."""
    if not messages:
        raise ValueError("a request needs at least one message")
    if messages[0].role != "user":
        raise ValueError("the first message must be from the user")
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1")
    if tools is not None and len({t.name for t in tools}) != len(tools):
        raise ValueError("tool names must be unique")
    return LLMRequest(
        system=system,
        messages=list(messages),
        tools=list(tools) if tools is not None else None,
        max_tokens=max_tokens,
        temperature=temperature,
        metadata=dict(metadata or {}),
    )


def refuse_temperature(temperature: float | None, backend: str) -> None:
    """Real backends refuse ``temperature``: current Claude models reject sampling parameters."""
    # docs/decisions.md "LLM client details": raise rather than silently ignore it.
    if temperature is not None:
        raise ValueError(f"{backend}: temperature is not supported by current Claude models")


def check_tool_calls(calls: Sequence[ToolCall], tools: Sequence[ToolSpec] | None) -> None:
    """Every tool call must name a tool that was offered."""
    offered = {t.name for t in tools or ()}
    unknown = sorted({c.name for c in calls} - offered)
    if unknown:
        raise LLMResponseFormatError(f"tool call(s) to tools not offered: {unknown}")


# ------------------------------------------------------------------ FakeLLM

Scripted = LLMResponse | str
Script = Iterable[Scripted] | Callable[[LLMRequest], Scripted]


class FakeLLM:
    """Scripted LLM for tests: a queue of responses, or a function of the request.

    A plain ``str`` in the script becomes a text response from model ``"fake"`` with zero usage.
    Every call is recorded in :attr:`calls` (including one that fails).
    """

    def __init__(self, script: Script) -> None:
        self._fn: Callable[[LLMRequest], Scripted] | None = None
        self._queue: list[Scripted] = []
        if callable(script):
            self._fn = script
        else:
            self._queue = list(script)
        self.calls: list[LLMRequest] = []

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec] | None = None,
        *,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> LLMResponse:
        request = make_request(system, messages, tools, max_tokens, temperature, metadata)
        self.calls.append(request)
        if self._fn is not None:
            out = self._fn(request)
        elif self._queue:
            out = self._queue.pop(0)
        else:
            raise FakeLLMScriptExhausted(f"no scripted response left (call {len(self.calls)})")
        resp = (
            LLMResponse(text=out, model="fake", usage=Usage(input_tokens=0, output_tokens=0))
            if isinstance(out, str)
            else out
        )
        check_tool_calls(resp.tool_calls, request.tools)
        return resp


# ------------------------------------------------------------------ choosing a backend


def get_llm_client(env: Mapping[str, str] | None = None) -> LLMClient:
    """The backend named by ``HARNESS_LLM_BACKEND`` (``cli`` when empty or unset).

    ``env`` defaults to the process environment after loading ``.env`` with python-dotenv
    (existing environment variables win). ``fake`` returns a :class:`FakeLLM` with an empty script,
    which fails on its first call: real runs never get fake answers by accident.
    """
    if env is None:
        from dotenv import find_dotenv, load_dotenv

        load_dotenv(find_dotenv(usecwd=True), override=False)
        env = os.environ
    backend = env.get("HARNESS_LLM_BACKEND", "").strip().lower() or "cli"
    if backend == "cli":
        from harness.llm.claude_cli import ClaudeCLIClient

        return ClaudeCLIClient.from_env(env)
    if backend == "api":
        from harness.llm.claude_api import ClaudeAPIClient

        return ClaudeAPIClient.from_env(env)
    if backend == "fake":
        return FakeLLM([])
    raise ValueError(f"HARNESS_LLM_BACKEND must be one of {', '.join(BACKENDS)} (or empty)")
