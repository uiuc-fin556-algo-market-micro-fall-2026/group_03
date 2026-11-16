"""``ClaudeAPIClient``: optional backend over the Anthropic API SDK (phase-1.md §1d).

Keyed by ``HARNESS_ANTHROPIC_API_KEY`` only, passed explicitly to the SDK: with an explicit key
the SDK consults no credential environment variables, so ``ANTHROPIC_API_KEY`` (which would make
Claude Code itself bill the API) is never read or needed (CLAUDE.md "Stack").

Native tool use with ``tool_choice`` auto. Thinking is left at the model's default (adaptive on
current models). The server-side refusal fallback is on by default.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import anthropic

from harness.llm.client import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    LLMAuthError,
    LLMBackendError,
    LLMResponse,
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

API_KEY_ENV = "HARNESS_ANTHROPIC_API_KEY"
DEFAULT_TIMEOUT_S = 600.0
# ASSUMPTION: refusal fallback on by default, routed by the server ("default" mode)
# (docs/decisions.md "LLM client details").
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeAPIClient:
    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_MODEL,
        effort: str | None = None,
        fallbacks: bool = True,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        sdk_client: Any | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.fallbacks = fallbacks
        # The key goes straight into the SDK client and is not kept on this object.
        self._sdk = sdk_client or anthropic.Anthropic(api_key=api_key, timeout=timeout_s)

    def __repr__(self) -> str:
        return f"ClaudeAPIClient(model={self.model!r})"

    @classmethod
    def from_env(cls, env: Mapping[str, str], **kwargs: Any) -> ClaudeAPIClient:
        key = env.get(API_KEY_ENV, "").strip()
        if not key:
            raise LLMAuthError(f"{API_KEY_ENV} is not set (needed for HARNESS_LLM_BACKEND=api)")
        return cls(api_key=key, **kwargs)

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
        refuse_temperature(temperature, "ClaudeAPIClient")
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "system": request.system,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.tools:
            params["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema}
                for t in request.tools
            ]
        if self.effort is not None:
            params["output_config"] = {"effort": self.effort}
        if self.fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        try:
            resp = self._sdk.beta.messages.create(**params)
        except anthropic.APITimeoutError as exc:
            raise LLMTimeoutError("Anthropic API request timed out") from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise LLMAuthError(f"Anthropic API rejected the key: {exc.status_code}") from exc
        except anthropic.RateLimitError as exc:
            raise LLMUsageLimitError("Anthropic API rate or usage limit reached (429)") from exc
        except anthropic.APIStatusError as exc:
            raise LLMBackendError(f"Anthropic API error {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMBackendError("could not reach the Anthropic API") from exc

        texts, calls = [], []
        for block in resp.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(id=block.id, name=block.name, arguments=dict(block.input)))
        check_tool_calls(calls, request.tools)
        u = resp.usage
        inputs = [
            v
            for v in (u.input_tokens, u.cache_creation_input_tokens, u.cache_read_input_tokens)
            if v is not None
        ]
        return LLMResponse(
            text="".join(texts) if texts or not calls else None,
            tool_calls=calls,
            usage=Usage(
                input_tokens=sum(inputs) if inputs else None, output_tokens=u.output_tokens
            ),
            model=resp.model,
            stop_reason=resp.stop_reason,
            raw={"backend": "api", "id": resp.id, "request_id": getattr(resp, "_request_id", None)},
        )
