"""``ClaudeCLIClient``: the default real backend, the ``claude`` CLI headless (phase-1.md §1d).

It runs on the user's Claude subscription login inside the container. Each call is a pure
completion with no agent powers:

- ``--tools ""`` turns off every built-in tool (no file edits, no shell, no web);
  ``--strict-mcp-config`` loads no MCP servers; ``--setting-sources ""`` loads no settings or hooks;
  ``--disable-slash-commands`` and ``--no-session-persistence`` keep it stateless.
- ``--system-prompt`` replaces Claude Code's own system prompt with ours.
- It runs with ``cwd`` set to a fresh, empty temp directory (deleted afterwards), so the CLI never
  loads this repo's ``CLAUDE.md`` or touches repo files.
- ``ANTHROPIC_API_KEY`` (and the other API credentials) are removed from its environment, so it
  always uses the subscription login, never an API key (CLAUDE.md "Stack").
- ``--bare`` is deliberately not used: in bare mode the CLI reads only ``ANTHROPIC_API_KEY`` and
  never the subscription login.

The CLI cannot take our tool JSON schemas, so with tools the prompt lists them and asks for a JSON
reply ``{"tool_calls": [...]}`` or ``{"text": ...}``; the reply is validated and, if it does not
parse, asked for once more. Calls per process are capped by ``HARNESS_LLM_MAX_CONCURRENCY``
(default 2) to stay within subscription limits.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from harness.llm.client import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    LLMAuthError,
    LLMBackendError,
    LLMRequest,
    LLMResponse,
    LLMResponseFormatError,
    LLMTimeoutError,
    LLMUsageLimitError,
    Message,
    ToolCall,
    ToolSpec,
    Usage,
    check_tool_calls,
    make_request,
    refuse_temperature,
)

CLAUDE_BIN = "claude"
DEFAULT_TIMEOUT_S = 300.0
# phase 5f: while the CLI updates itself it can be missing or half-written for a while; a call
# waits up to BINARY_RETRIES x BINARY_WAIT_S for it before failing
BINARY_WAIT_S = 10.0
BINARY_RETRIES = 12
DEFAULT_MAX_CONCURRENCY = 2
MAX_CONCURRENCY_ENV = "HARNESS_LLM_MAX_CONCURRENCY"
# Credentials that would make the CLI bill an API account instead of the subscription.
STRIPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "HARNESS_ANTHROPIC_API_KEY")
MAX_ERROR_EXCERPT = 300

# ASSUMPTION: how the CLI words these failures (docs/decisions.md "LLM client details").
# Checked against real output via scripts/llm_ping.py where possible; extend on new wordings.
USAGE_LIMIT_PATTERNS = (
    r"usage limit",
    r"limit reached",
    r"rate[ _]limit",
    r"\b429\b",
    r"out of (extra )?usage",
)
AUTH_PATTERNS = (
    r"not logged in",
    r"/login",
    r"invalid api key",
    r"oauth token",
    r"authentication",
    r"\b401\b",
)


# ------------------------------------------------------------------ concurrency

_limits_lock = threading.Lock()
_limits: dict[int, threading.BoundedSemaphore] = {}


def _semaphore(n: int) -> threading.BoundedSemaphore:
    """One semaphore per limit value, shared by every client in this process."""
    with _limits_lock:
        if n not in _limits:
            _limits[n] = threading.BoundedSemaphore(n)
        return _limits[n]


def reset_concurrency_limits() -> None:
    """Forget the shared semaphores (tests only)."""
    with _limits_lock:
        _limits.clear()


# ------------------------------------------------------------------ structured replies


class _CallOut(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1)
    arguments: dict[str, Any]


class _Reply(BaseModel):
    """The JSON object the model must reply with when tools are offered."""

    model_config = ConfigDict(extra="forbid", strict=True)
    text: str | None = None
    tool_calls: list[_CallOut] | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> _Reply:
        if (self.text is None) == (self.tool_calls is None):
            raise ValueError('reply must have exactly one of "text" or "tool_calls"')
        if self.tool_calls is not None and not self.tool_calls:
            raise ValueError('"tool_calls" must not be empty')
        return self


_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def _parse_reply(raw: str, tools: Sequence[ToolSpec]) -> tuple[str | None, list[ToolCall]]:
    """Parse and check a tool-mode reply; ``LLMResponseFormatError`` if it is not valid."""
    body = raw.strip()
    fenced = _FENCE.match(body)
    if fenced:
        body = fenced.group(1)
    try:
        reply = _Reply.model_validate(json.loads(body))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise LLMResponseFormatError(f"reply is not the required JSON object: {exc}") from exc
    if reply.tool_calls is None:
        return reply.text, []
    calls = [
        ToolCall(id=f"call_{i}", name=c.name, arguments=c.arguments)
        for i, c in enumerate(reply.tool_calls, start=1)
    ]
    check_tool_calls(calls, tools)
    by_name = {t.name: t for t in tools}
    for c in calls:
        required = by_name[c.name].input_schema.get("required", [])
        missing = sorted(set(required) - set(c.arguments))
        if missing:
            raise LLMResponseFormatError(f"tool call {c.name!r} is missing arguments {missing}")
    return None, calls


# ------------------------------------------------------------------ prompt rendering


def _render(request: LLMRequest) -> str:
    msgs = request.messages
    if len(msgs) == 1 and not request.tools:
        return msgs[0].content
    parts = []
    if len(msgs) > 1:
        parts.append("The conversation so far:\n<conversation>")
        for m in msgs:
            parts.append(f'<message role="{m.role}">\n{m.content}\n</message>')
        parts.append("</conversation>\nReply as the assistant to the last user message.")
    else:
        parts.append(msgs[0].content)
    if request.tools:
        tools = "\n".join(json.dumps(t.model_dump()) for t in request.tools)
        parts.append(
            "\nYou can call these tools, one per line (JSON Schema for each tool's arguments):\n"
            + tools
            + "\n\nReply with ONLY one JSON object, no other text, in one of these two forms:\n"
            + '{"text": "<your reply>"}\n'
            + '{"tool_calls": [{"name": "<tool name>", "arguments": {<arguments>}}]}'
        )
    return "\n".join(parts)


def _retry_prompt(request: LLMRequest, bad: str, error: str) -> LLMRequest:
    fix = Message(
        role="user",
        content=(
            f"Your previous reply was not valid ({error}). Reply again with ONLY the JSON object "
            'in one of the two forms: {"text": ...} or {"tool_calls": [...]}.'
        ),
    )
    previous = Message(role="assistant", content=bad or "(empty)")
    return request.model_copy(update={"messages": [*request.messages, previous, fix]})


# ------------------------------------------------------------------ the client


def _excerpt(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_ERROR_EXCERPT else text[:MAX_ERROR_EXCERPT] + "…"


def _classify(message: str) -> type[LLMBackendError | LLMUsageLimitError | LLMAuthError]:
    lowered = message.lower()
    if any(re.search(p, lowered) for p in USAGE_LIMIT_PATTERNS):
        return LLMUsageLimitError
    if any(re.search(p, lowered) for p in AUTH_PATTERNS):
        return LLMAuthError
    return LLMBackendError


def _usage(out: Mapping[str, Any]) -> Usage:
    u = out.get("usage")
    if not isinstance(u, dict):
        return Usage()
    # ASSUMPTION: input tokens include cache writes and reads, i.e. every input token the
    # per-event budget pays for (docs/decisions.md "LLM client details").
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    parts: list[int] = [int(u[k]) for k in keys if u.get(k) is not None]
    output = u.get("output_tokens")
    return Usage(
        input_tokens=sum(parts) if parts else None,
        output_tokens=int(output) if output is not None else None,
    )


class ClaudeCLIClient:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        claude_bin: str = CLAUDE_BIN,
        binary_wait_s: float = BINARY_WAIT_S,
        binary_retries: int = BINARY_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        self.model = model
        self.timeout_s = timeout_s
        self.max_concurrency = max_concurrency
        self.claude_bin = claude_bin
        self.binary_wait_s = binary_wait_s
        self.binary_retries = binary_retries
        self._sleep = sleep

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> ClaudeCLIClient:
        raw = env.get(MAX_CONCURRENCY_ENV, "").strip()
        if not raw:
            return cls()
        if not raw.isdigit() or int(raw) < 1:
            raise ValueError(f"{MAX_CONCURRENCY_ENV} must be a positive integer (or empty)")
        return cls(max_concurrency=int(raw))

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
        refuse_temperature(temperature, "ClaudeCLIClient")
        out = self._run(request)
        usage = _usage(out)
        attempts = 1
        result = str(out.get("result") or "")
        if request.tools:
            try:
                text, calls = _parse_reply(result, request.tools)
            except LLMResponseFormatError as first:
                attempts = 2
                out = self._run(_retry_prompt(request, result, str(first)))
                usage = usage + _usage(out)
                result = str(out.get("result") or "")
                text, calls = _parse_reply(result, request.tools)  # raises if still bad
        else:
            text, calls = result, []
        model_usage = out.get("modelUsage")
        model = next(iter(model_usage), self.model) if isinstance(model_usage, dict) else self.model
        return LLMResponse(
            text=text,
            tool_calls=calls,
            usage=usage,
            model=str(model),
            stop_reason=str(out.get("stop_reason") or out.get("subtype") or "") or None,
            raw={
                "backend": "cli",
                "attempts": attempts,
                "session_id": out.get("session_id"),
                "total_cost_usd": out.get("total_cost_usd"),
                "duration_ms": out.get("duration_ms"),
                # ASSUMPTION: the CLI has no max-tokens flag (docs/decisions.md).
                "max_tokens_not_enforced": request.max_tokens,
            },
        )

    def _command(self, system: str) -> list[str]:
        return [
            self.claude_bin,
            "--print",
            "--output-format",
            "json",
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--system-prompt",
            system,
            "--model",
            self.model,
        ]

    def _run(self, request: LLMRequest) -> dict[str, Any]:
        env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV}
        with (
            _semaphore(self.max_concurrency),
            tempfile.TemporaryDirectory(prefix="harness-llm-") as empty_dir,
        ):
            attempt = 0
            while True:
                try:
                    proc = subprocess.run(
                        self._command(request.system),
                        input=_render(request),
                        capture_output=True,
                        text=True,
                        cwd=empty_dir,
                        env=env,
                        timeout=self.timeout_s,
                        check=False,
                    )
                    break
                except subprocess.TimeoutExpired as exc:
                    raise LLMTimeoutError(
                        f"claude CLI timed out after {self.timeout_s:g}s"
                    ) from exc
                except OSError as exc:
                    # Phase 5f: the CLI can be missing or half-written for a moment while it
                    # updates itself (seen in a real run: "not found", then "Exec format error").
                    # No call reached the model: wait and try again, then fail as a backend
                    # error (never an uncaught OSError that ends the run).
                    if attempt >= self.binary_retries:
                        what = "not found" if isinstance(exc, FileNotFoundError) else "can't start"
                        raise LLMBackendError(
                            f"claude CLI {what} ({self.claude_bin!r}) after "
                            f"{attempt} retries: {type(exc).__name__}"
                        ) from exc
                    attempt += 1
                    self._sleep(self.binary_wait_s)
        return self._check(proc)

    @staticmethod
    def _check(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
        out: dict[str, Any] | None = None
        if proc.stdout.strip():
            try:
                parsed = json.loads(proc.stdout)
            except json.JSONDecodeError:
                parsed = None
            out = parsed if isinstance(parsed, dict) else None
        failed = proc.returncode != 0 or out is None or bool(out.get("is_error"))
        if not failed:
            assert out is not None
            return out
        message = " ".join(
            s for s in ((out or {}).get("result"), proc.stderr) if isinstance(s, str) and s.strip()
        )
        if out is None and not message:
            raise LLMBackendError(
                f"claude CLI exited {proc.returncode} without JSON output: {_excerpt(proc.stdout)}"
            )
        if out is None and proc.returncode == 0:
            raise LLMBackendError(f"claude CLI output is not JSON: {_excerpt(proc.stdout)}")
        error = _classify(message)
        raise error(f"claude CLI failed (exit {proc.returncode}): {_excerpt(message)}")
