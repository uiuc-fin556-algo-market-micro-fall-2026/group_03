"""Make one tiny real LLM call through the configured backend (phase-1.md §1d). Manual use only.

    uv run python scripts/llm_ping.py

Uses ``HARNESS_LLM_BACKEND`` (empty: the ``claude`` CLI on your subscription login). Prints the
reply, the model and the token usage. Never prints credentials. Refuses to run when
``ANTHROPIC_API_KEY`` is set, because then Claude Code may bill that key instead of your
subscription (CLAUDE.md "Stack").
"""

from __future__ import annotations

import os
import sys
import time

from dotenv import find_dotenv, load_dotenv

from harness.llm.client import LLMError, Message, get_llm_client


def main() -> int:
    load_dotenv(find_dotenv(usecwd=True), override=False)
    if os.environ.get("ANTHROPIC_API_KEY"):
        print(
            "error: ANTHROPIC_API_KEY is set. Remove it (use HARNESS_ANTHROPIC_API_KEY for the "
            "api backend), open a new terminal, and try again.",
            file=sys.stderr,
        )
        return 2
    backend = os.environ.get("HARNESS_LLM_BACKEND", "").strip() or "cli"
    client = get_llm_client()
    started = time.perf_counter()
    try:
        resp = client.complete(
            "You are a connectivity check. Answer in one short sentence.",
            [Message(role="user", content="Reply with the word 'pong' and nothing else.")],
            max_tokens=50,
            metadata={"purpose": "llm_ping"},
        )
    except LLMError as exc:
        print(f"error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1
    elapsed = time.perf_counter() - started
    print(f"backend: {backend}")
    print(f"model:   {resp.model}")
    print(f"reply:   {resp.text!r}")
    print(f"usage:   input={resp.usage.input_tokens} output={resp.usage.output_tokens} tokens")
    print(f"stop:    {resp.stop_reason}   time: {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
