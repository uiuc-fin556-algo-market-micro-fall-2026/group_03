"""The one generic loop every LLM role runs through (phase-2.md §2c).

    build prompt -> budget check -> LLMClient.complete(role's tools) -> run tool calls through the
    registry -> append results -> repeat, until declare_done, the step cap or the budget cap.

One step is one LLM call. The budget is checked **before** every call; when it is exhausted the
role stops cleanly with status ``budget_exhausted``. Every LLM call is written to ``llm_calls``
and to the budget meter; every tool call is logged by the registry.

``Message`` holds text only, so the conversation is rendered the same way for every backend:

- the model's turn: JSON ``{"text": ..., "tool_calls": [{"id", "name", "arguments"}]}``;
- tool results: one user message, ``<tool_results>`` holding one ``<tool_result ...>`` block per
  call. Each block holds the ``ToolResult`` as JSON, with ``<`` written as ``\\u003c``, so text
  from a document can never close a block or open a fake one. Results marked untrusted carry
  the notice on a ``NOTICE:`` line (prompt-injection guard, docs/decisions.md).

A reply the client could not use (``LLMResponseFormatError``, e.g. a call to a tool that was not
offered) is reported back as a ``<runtime_error>`` and the role continues; any other LLM error
stops the role with status ``llm_error``.
"""

from __future__ import annotations

import html
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from harness.llm.client import (
    DEFAULT_MAX_TOKENS,
    LLMClient,
    LLMError,
    LLMResponse,
    LLMResponseFormatError,
    Message,
)
from harness.store.logs import LLMCallRecord
from harness.tools.context import ToolContext
from harness.tools.registry import Registry, ToolResult

RoleStatus = Literal["done", "step_cap", "budget_exhausted", "llm_error"]

NUDGE = (
    "You replied without calling a tool. Continue with a tool call; when your work is "
    "complete, call declare_done."
)
MAX_ERROR_CHARS = 300

# Which field of a write tool's result names the object it wrote.
WRITTEN_ID_KEYS: dict[str, str] = {
    "write_claim": "claim_id",
    "update_actor_profile": "actor_id",
    "propose_estimate": "estimate_id",
    "declare_no_effect": "estimate_id",
}


@dataclass(frozen=True)
class RoleResult:
    role: str
    agent_id: str
    status: RoleStatus
    steps: int
    tokens_in: int
    tokens_out: int
    tool_calls: int
    written: tuple[str, ...]  # ids of the objects this instance wrote, in order, no repeats
    last_results: dict[str, dict[str, Any]] = field(default_factory=dict)  # last ok, per tool
    summary: str | None = None  # from declare_done
    error: str | None = None


# ------------------------------------------------------------------ rendering


def _json_data(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def render_assistant(resp: LLMResponse) -> str:
    calls = [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in resp.tool_calls]
    return json.dumps({"text": resp.text, "tool_calls": calls}, ensure_ascii=False)


def render_tool_results(results: Sequence[tuple[str, str, ToolResult]]) -> str:
    """One user message holding every (call id, tool name, result) as delimited data."""
    blocks = []
    for call_id, name, res in results:
        attrs = (
            f'id="{html.escape(call_id, quote=True)}" tool="{html.escape(name, quote=True)}" '
            f'ok="{str(res.ok).lower()}" untrusted="{str(res.untrusted_content).lower()}"'
        )
        lines = [f"<tool_result {attrs}>"]
        if res.notice:
            lines.append(f"NOTICE: {res.notice}")
        lines.append(_json_data(res.model_dump(mode="json")))
        lines.append("</tool_result>")
        blocks.append("\n".join(lines))
    return "<tool_results>\n" + "\n".join(blocks) + "\n</tool_results>"


def render_runtime_error(code: str, message: str) -> str:
    payload = _json_data({"error": {"code": code, "message": message[:MAX_ERROR_CHARS]}})
    return f"<runtime_error>\n{payload}\n</runtime_error>"


# ------------------------------------------------------------------ the loop


def _attempts(resp: LLMResponse | None) -> int | None:
    n = resp.raw.get("attempts") if resp is not None else None
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None


def _backend(llm: LLMClient, resp: LLMResponse | None) -> str:
    named = resp.raw.get("backend") if resp is not None else None
    return named if isinstance(named, str) and named else type(llm).__name__


def run_role(
    *,
    role: str,
    system: str,
    task: str,
    llm: LLMClient,
    registry: Registry,
    ctx: ToolContext,
    max_steps: int,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> RoleResult:
    """Run one role instance to completion. Never raises for model or tool misbehaviour."""
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")
    tools = registry.list_tools(role)
    messages: list[Message] = [Message(role="user", content=task)]
    steps = tokens_in = tokens_out = n_tool_calls = 0
    written: list[str] = []
    last_results: dict[str, dict[str, Any]] = {}
    summary: str | None = None

    def finish(status: RoleStatus, error: str | None = None) -> RoleResult:
        return RoleResult(
            role=role,
            agent_id=ctx.agent_id,
            status=status,
            steps=steps,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            tool_calls=n_tool_calls,
            written=tuple(written),
            last_results=last_results,
            summary=summary,
            error=error,
        )

    def log_llm(resp: LLMResponse | None, started: float, error: str | None) -> None:
        ctx.store.logs.log_llm_call(
            LLMCallRecord(
                run_id=ctx.run_id,
                role=role,
                agent_id=ctx.agent_id,
                backend=_backend(llm, resp),
                model=resp.model if resp is not None else None,
                tokens_in=resp.usage.input_tokens if resp is not None else None,
                tokens_out=resp.usage.output_tokens if resp is not None else None,
                attempts=_attempts(resp),
                latency_ms=(time.perf_counter() - started) * 1000.0,
                ok=error is None,
                error=error,
                created_at=ctx.clock.now(),
            )
        )

    def tell(text: str) -> None:
        """Add runtime text to the conversation, merged into a trailing user turn."""
        last = messages[-1]
        if last.role == "user":
            messages[-1] = Message(role="user", content=f"{last.content}\n\n{text}")
        else:
            messages.append(Message(role="user", content=text))

    while steps < max_steps:
        if not ctx.budget.try_acquire_call():
            return finish("budget_exhausted")
        steps += 1
        started = time.perf_counter()
        metadata = {"run_id": ctx.run_id, "role": role, "agent_id": ctx.agent_id, "step": steps}
        try:
            resp = llm.complete(system, messages, tools, max_tokens=max_tokens, metadata=metadata)
        except LLMResponseFormatError as exc:
            ctx.budget.record_usage(None, None)
            error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            log_llm(None, started, error)
            tell(render_runtime_error("invalid_reply", f"your last reply was not used: {exc}"))
            continue
        except LLMError as exc:
            ctx.budget.record_usage(None, None)
            error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            log_llm(None, started, error)
            return finish("llm_error", error)
        ctx.budget.record_usage(resp.usage.input_tokens, resp.usage.output_tokens)
        tokens_in += resp.usage.input_tokens or 0
        tokens_out += resp.usage.output_tokens or 0
        log_llm(resp, started, None)
        messages.append(Message(role="assistant", content=render_assistant(resp)))

        if not resp.tool_calls:
            messages.append(Message(role="user", content=NUDGE))
            continue
        results: list[tuple[str, str, ToolResult]] = []
        finished = False
        for call in resp.tool_calls:
            res = registry.call(role, call.name, call.arguments, ctx)
            n_tool_calls += 1
            results.append((call.id, call.name, res))
            if res.ok and res.result is not None:
                last_results[call.name] = res.result
                written_id = res.result.get(WRITTEN_ID_KEYS.get(call.name, ""))
                if isinstance(written_id, str) and written_id not in written:
                    written.append(written_id)
                if call.name == "declare_done":
                    finished = True
                    summary = res.result.get("summary")
        messages.append(Message(role="user", content=render_tool_results(results)))
        if finished:
            return finish("done")
    return finish("step_cap")
