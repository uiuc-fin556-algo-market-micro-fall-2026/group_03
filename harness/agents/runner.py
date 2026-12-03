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
offered) is reported back as a ``<runtime_error>`` and the role continues. Any other LLM error
(a timeout, a backend error) is retried once, as a fresh step with the history so far
(:data:`ROLE_LLM_RETRIES`, phase 5g): the retry takes its own budget slot and counts toward the
step cap. A second error in a row stops the role with status ``llm_error``.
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

RoleStatus = Literal["done", "step_cap", "budget_exhausted", "role_budget_exhausted", "llm_error"]

NUDGE = (
    "You replied without calling a tool. Continue with a tool call; when your work is "
    "complete, call declare_done."
)
MAX_ERROR_CHARS = 300
SAVE_NOTE = (
    "Runtime note: your step or token budget is nearly used up. Save your work now "
    "(store what you have found with the tools), then call declare_done."
)
SAVE_WHEN_STEPS_LEFT = 2
SAVE_WHEN_TOKENS_LEFT = 0.15  # share of the role's token cap
# ASSUMPTION (5g, approved): LLM errors in a row a run absorbs before it stops as llm_error.
ROLE_LLM_RETRIES = 1
DEFAULT_KEEP_RECENT_RESULTS = 3  # ASSUMPTION (2e): see docs/decisions.md "Session 2e"

# Which field of a write tool's result names the object it wrote.
WRITTEN_ID_KEYS: dict[str, str] = {
    "write_claim": "claim_id",
    "write_market_claim": "claim_id",  # phase 4b
    "update_actor_profile": "actor_id",
    "propose_estimate": "estimate_id",
    "propose_exposure_estimate": "estimate_id",  # 7c v2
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


DIGEST_NOTE = (
    "older results, shortened by the runtime: ids, titles and errors only; "
    "call the tool again if you need the full result"
)
_DIGEST_TEXT = 80
_DIGEST_ITEMS = 10
_DIGEST_TITLE = 60


def _keep_in_item(key: str) -> bool:
    return key in ("id", "title", "status", "ticker") or key.endswith("_id")


def _digest_value(value: Any, *, in_item: bool = False) -> Any:
    """Keep what identifies things: ids, titles (cut), statuses and short scalars; drop text.

    Inside list items only id-like keys, ``title``, ``status`` and ``ticker`` are kept.
    """
    if isinstance(value, bool | int | float) or value is None:
        return value
    if isinstance(value, str):
        if in_item:
            return value if len(value) <= _DIGEST_TITLE else value[: _DIGEST_TITLE - 1] + "…"
        return value if len(value) <= _DIGEST_TEXT else None
    if isinstance(value, list):
        kept = [_digest_value(v, in_item=True) for v in value[:_DIGEST_ITEMS]]
        if len(value) > _DIGEST_ITEMS:
            kept.append(f"... {len(value) - _DIGEST_ITEMS} more")
        return kept
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in ("text", "snippet", "quoted_span", "rationale", "notice"):
                continue
            if in_item and not _keep_in_item(k):
                continue
            d = _digest_value(v, in_item=in_item)
            if d is not None and d != [] and d != {}:
                out[k] = d
        return out
    return None


def render_digest(results: Sequence[tuple[str, str, ToolResult]]) -> str:
    """The shortened form of an old tool-results turn (session 2e). Still delimited data."""
    lines = []
    for call_id, name, res in results:
        entry: dict[str, Any] = {"id": call_id, "tool": name, "ok": res.ok}
        if res.error is not None:
            entry["error"] = {"code": res.error.code, "message": res.error.message[:120]}
        elif res.result is not None:
            entry["result"] = _digest_value(res.result)
        lines.append(_json_data(entry))
    return (
        f'<tool_results_digest note="{DIGEST_NOTE}">\n'
        + "\n".join(lines)
        + "\n</tool_results_digest>"
    )


@dataclass
class _Turn:
    """One turn of the conversation. A tool-results turn also carries its shortened digest;
    runtime notes added to a user turn are kept in both forms."""

    role: Literal["user", "assistant"]
    full: str
    digest: str | None = None
    notes: list[str] = field(default_factory=list)


def _view(history: Sequence[_Turn], keep_recent: int) -> list[Message]:
    """Messages for the next call: the last ``keep_recent`` tool-results turns in full, older
    ones as digests."""
    with_digest = [i for i, t in enumerate(history) if t.digest is not None]
    short = set(with_digest[:-keep_recent]) if len(with_digest) > keep_recent else set()
    out = []
    for i, t in enumerate(history):
        body = t.digest if i in short and t.digest is not None else t.full
        out.append(Message(role=t.role, content="\n\n".join([body, *t.notes])))
    return out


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
    keep_recent_results: int = DEFAULT_KEEP_RECENT_RESULTS,
    max_role_tokens: int | None = None,
    finish_on: frozenset[str] = frozenset({"declare_done"}),
) -> RoleResult:
    """Run one role instance to completion. Never raises for model or tool misbehaviour.

    The run ends when a tool in ``finish_on`` succeeds (``declare_done`` by default; the
    reasoning reviewer ends on its verdict, phase 4d, so a review costs one call)."""
    if max_steps < 1:
        raise ValueError("max_steps must be at least 1")
    tools = registry.list_tools(role)
    if keep_recent_results < 1:
        raise ValueError("keep_recent_results must be at least 1")
    history: list[_Turn] = [_Turn("user", task)]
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
                event_id=ctx.budget.current_event,
            )
        )

    def tell(text: str) -> None:
        """Add runtime text to the conversation, merged into a trailing user turn."""
        last = history[-1]
        if last.role == "user":
            last.notes.append(text)
        else:
            history.append(_Turn("user", text))

    warned = False
    errors_in_a_row = 0
    while steps < max_steps:
        spent = tokens_in + tokens_out
        if max_role_tokens is not None and spent >= max_role_tokens:
            return finish("role_budget_exhausted")
        low_tokens = (
            max_role_tokens is not None
            and max_role_tokens - spent < SAVE_WHEN_TOKENS_LEFT * max_role_tokens
        )
        if not warned and (max_steps - steps <= SAVE_WHEN_STEPS_LEFT or low_tokens):
            tell(SAVE_NOTE)
            warned = True
        if not ctx.budget.try_acquire_call():
            return finish("budget_exhausted")
        steps += 1
        started = time.perf_counter()
        metadata = {"run_id": ctx.run_id, "role": role, "agent_id": ctx.agent_id, "step": steps}
        try:
            messages = _view(history, keep_recent_results)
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
            errors_in_a_row += 1
            if errors_in_a_row > ROLE_LLM_RETRIES:
                return finish("llm_error", error)
            continue  # the same step again, from the same history
        errors_in_a_row = 0
        ctx.budget.record_usage(resp.usage.input_tokens, resp.usage.output_tokens)
        tokens_in += resp.usage.input_tokens or 0
        tokens_out += resp.usage.output_tokens or 0
        log_llm(resp, started, None)
        history.append(_Turn("assistant", render_assistant(resp)))

        if not resp.tool_calls:
            history.append(_Turn("user", NUDGE))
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
                if call.name in finish_on:
                    finished = True
                    if call.name == "declare_done":
                        summary = res.result.get("summary")
        history.append(_Turn("user", render_tool_results(results), digest=render_digest(results)))
        if finished:
            return finish("done")
    return finish("step_cap")
