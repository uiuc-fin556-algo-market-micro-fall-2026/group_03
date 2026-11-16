"""``get_llm_client`` picks the backend from ``HARNESS_LLM_BACKEND`` (phase-1.md §1d)."""

from __future__ import annotations

from typing import Any

import anthropic
import pytest

from harness.llm.claude_api import ClaudeAPIClient
from harness.llm.claude_cli import ClaudeCLIClient
from harness.llm.client import FakeLLM, FakeLLMScriptExhausted, Message, get_llm_client


@pytest.mark.parametrize("env", [{}, {"HARNESS_LLM_BACKEND": ""}, {"HARNESS_LLM_BACKEND": " CLI "}])
def test_cli_is_the_default(env: dict[str, str]) -> None:
    assert isinstance(get_llm_client(env), ClaudeCLIClient)


def test_cli_gets_the_concurrency_setting() -> None:
    env = {"HARNESS_LLM_BACKEND": "cli", "HARNESS_LLM_MAX_CONCURRENCY": "3"}
    client = get_llm_client(env)
    assert isinstance(client, ClaudeCLIClient) and client.max_concurrency == 3


def test_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: object())
    env = {"HARNESS_LLM_BACKEND": "api", "HARNESS_ANTHROPIC_API_KEY": "k"}
    assert isinstance(get_llm_client(env), ClaudeAPIClient)


def test_fake_never_answers() -> None:
    client = get_llm_client({"HARNESS_LLM_BACKEND": "fake"})
    assert isinstance(client, FakeLLM)
    with pytest.raises(FakeLLMScriptExhausted):
        client.complete("s", [Message(role="user", content="x")])


def test_unknown_backend() -> None:
    with pytest.raises(ValueError, match="cli, api, fake"):
        get_llm_client({"HARNESS_LLM_BACKEND": "openai"})


def test_reads_dotenv_when_no_env_given(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    (tmp_path / ".env").write_text("HARNESS_LLM_BACKEND=fake\n")
    monkeypatch.chdir(tmp_path)
    # setenv then delenv: monkeypatch restores the original state, even though load_dotenv
    # sets the variable after this point
    monkeypatch.setenv("HARNESS_LLM_BACKEND", "placeholder")
    monkeypatch.delenv("HARNESS_LLM_BACKEND")
    assert isinstance(get_llm_client(), FakeLLM)
