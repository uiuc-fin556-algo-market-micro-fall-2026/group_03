"""ClaudeCLIClient with ``subprocess.run`` mocked: no real CLI, no network (phase-1.md §1d)."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from harness.llm import claude_cli
from harness.llm.claude_cli import ClaudeCLIClient
from harness.llm.client import (
    LLMAuthError,
    LLMBackendError,
    LLMClient,
    LLMResponseFormatError,
    LLMTimeoutError,
    LLMUsageLimitError,
    Message,
    ToolSpec,
)

REPO = Path(__file__).resolve().parents[2]
USER = [Message(role="user", content="What is 2+2?")]
LOOKUP = ToolSpec(
    name="lookup",
    description="Look up an entity by id.",
    input_schema={
        "type": "object",
        "properties": {"id": {"type": "string"}},
        "required": ["id"],
    },
)
SECRET = "sentinel-value-that-must-never-appear"  # not key-shaped, so the scanner stays quiet


def cli_json(result: str, *, is_error: bool = False, **extra: Any) -> str:
    out = {
        "type": "result",
        "subtype": "error" if is_error else "success",
        "is_error": is_error,
        "result": result,
        "session_id": "sess-1",
        "total_cost_usd": 0.001,
        "usage": {
            "input_tokens": 10,
            "cache_creation_input_tokens": 5,
            "cache_read_input_tokens": 100,
            "output_tokens": 7,
        },
        "modelUsage": {"claude-opus-5-5": {"inputTokens": 115, "outputTokens": 7}},
    }
    out.update(extra)
    return json.dumps(out)


@dataclass
class FakeRun:
    """Stands in for ``subprocess.run``: replays outputs and records each call."""

    outputs: list[Any]  # str stdout, a CompletedProcess, or an exception to raise
    calls: list[dict[str, Any]] = field(default_factory=list)
    on_call: Callable[[dict[str, Any]], None] | None = None

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        call = {"cmd": cmd, **kwargs}
        cwd = Path(kwargs["cwd"])
        call["cwd_existed_empty"] = cwd.is_dir() and not any(cwd.iterdir())
        self.calls.append(call)
        if self.on_call:
            self.on_call(call)
        out = self.outputs.pop(0)
        if isinstance(out, BaseException):
            raise out
        if isinstance(out, subprocess.CompletedProcess):
            return out
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> Callable[..., FakeRun]:
    def install(*outputs: Any, on_call: Callable[[dict[str, Any]], None] | None = None) -> FakeRun:
        fake = FakeRun(list(outputs), on_call=on_call)
        monkeypatch.setattr(claude_cli.subprocess, "run", fake)
        return fake

    return install


@pytest.fixture
def client() -> ClaudeCLIClient:
    return ClaudeCLIClient(timeout_s=30)


# ------------------------------------------------------------------ the subprocess call


def test_plain_completion(run: Callable[..., FakeRun], client: ClaudeCLIClient) -> None:
    fake = run(cli_json("4"))
    assert isinstance(client, LLMClient)
    resp = client.complete("You are terse.", USER)
    assert resp.text == "4" and resp.tool_calls == []
    assert resp.model == "claude-opus-5-5"
    # input tokens include cache writes and reads: every token the budget pays for
    assert (resp.usage.input_tokens, resp.usage.output_tokens) == (115, 7)
    assert resp.raw["backend"] == "cli" and resp.raw["attempts"] == 1
    (call,) = fake.calls
    assert call["input"] == "What is 2+2?"  # the prompt goes in on stdin, never argv
    assert "What is 2+2?" not in " ".join(call["cmd"])
    assert call["timeout"] == 30
    assert call["capture_output"] is True and call["text"] is True and call["check"] is False


def test_command_disables_every_agent_power(
    run: Callable[..., FakeRun], client: ClaudeCLIClient
) -> None:
    fake = run(cli_json("ok"))
    client.complete("SYS", USER)
    cmd = fake.calls[0]["cmd"]
    assert cmd[0] == "claude"

    def value(flag: str) -> str:
        return cmd[cmd.index(flag) + 1]

    assert "--print" in cmd
    assert value("--output-format") == "json"
    assert value("--tools") == ""  # no built-in tools: no files, no shell, no web
    assert "--strict-mcp-config" in cmd  # no MCP servers
    assert "--no-session-persistence" in cmd
    assert "--disable-slash-commands" in cmd
    assert value("--setting-sources") == ""  # no user/project/local settings or hooks
    assert value("--system-prompt") == "SYS"  # replaces Claude Code's own system prompt
    assert value("--model") == "claude-opus-5-5"
    assert "--bare" not in cmd  # --bare cannot use the subscription login
    for dangerous in ("--dangerously-skip-permissions", "--add-dir", "--allowedTools"):
        assert dangerous not in cmd


def test_runs_in_a_fresh_empty_temp_dir_outside_the_repo(
    run: Callable[..., FakeRun], client: ClaudeCLIClient
) -> None:
    fake = run(cli_json("a"), cli_json("b"))
    client.complete("s", USER)
    client.complete("s", USER)
    dirs = [Path(c["cwd"]) for c in fake.calls]
    assert all(c["cwd_existed_empty"] for c in fake.calls)
    assert dirs[0] != dirs[1]
    for d in dirs:
        assert not d.resolve().is_relative_to(REPO)
        assert not d.exists()  # cleaned up afterwards


def test_api_keys_are_stripped_from_the_subprocess_env(
    run: Callable[..., FakeRun], client: ClaudeCLIClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", SECRET)
    monkeypatch.setenv("HARNESS_ANTHROPIC_API_KEY", SECRET)
    monkeypatch.setenv("SOME_OTHER_VAR", "kept")
    fake = run(cli_json("ok"))
    client.complete("s", USER)
    env = fake.calls[0]["env"]
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "HARNESS_ANTHROPIC_API_KEY"):
        assert name not in env
    assert env["SOME_OTHER_VAR"] == "kept"
    assert SECRET not in json.dumps(fake.calls[0]["cmd"])


def test_conversation_is_rendered_into_the_prompt(
    run: Callable[..., FakeRun], client: ClaudeCLIClient
) -> None:
    fake = run(cli_json("fine"))
    history = [
        Message(role="user", content="first question"),
        Message(role="assistant", content="first answer"),
        Message(role="user", content="follow-up"),
    ]
    client.complete("s", history)
    prompt = fake.calls[0]["input"]
    assert prompt.index("first question") < prompt.index("first answer") < prompt.index("follow-up")
    assert 'role="assistant"' in prompt


def test_max_tokens_is_recorded_not_enforced(
    run: Callable[..., FakeRun], client: ClaudeCLIClient
) -> None:
    run(cli_json("ok"))
    resp = client.complete("s", USER, max_tokens=123)
    assert resp.raw["max_tokens_not_enforced"] == 123


def test_temperature_is_refused(run: Callable[..., FakeRun], client: ClaudeCLIClient) -> None:
    fake = run()
    with pytest.raises(ValueError, match="temperature"):
        client.complete("s", USER, temperature=0.2)
    assert fake.calls == []


# ------------------------------------------------------------------ tool calls via JSON replies


def test_tool_list_goes_into_the_prompt_and_tool_calls_are_parsed(
    run: Callable[..., FakeRun], client: ClaudeCLIClient
) -> None:
    reply = json.dumps({"tool_calls": [{"name": "lookup", "arguments": {"id": "SYN_ENRG"}}]})
    fake = run(cli_json(reply))
    resp = client.complete("s", USER, tools=[LOOKUP])
    prompt = fake.calls[0]["input"]
    assert '"name": "lookup"' in prompt and '"required": ["id"]' in prompt
    assert '{"tool_calls"' in prompt and '{"text"' in prompt  # the reply contract
    assert resp.text is None
    (call,) = resp.tool_calls
    assert (call.name, call.arguments) == ("lookup", {"id": "SYN_ENRG"})
    assert call.id


def test_text_reply_in_tool_mode(run: Callable[..., FakeRun], client: ClaudeCLIClient) -> None:
    run(cli_json('```json\n{"text": "no tool needed"}\n```'))  # a code fence is tolerated
    resp = client.complete("s", USER, tools=[LOOKUP])
    assert resp.text == "no tool needed" and resp.tool_calls == []


@pytest.mark.parametrize(
    "bad",
    [
        "not json at all",
        json.dumps({"tool_calls": [{"name": "nope", "arguments": {}}]}),  # tool not offered
        json.dumps({"tool_calls": [{"name": "lookup", "arguments": {}}]}),  # missing "id"
        json.dumps({"tool_calls": []}),
        json.dumps({"text": "x", "tool_calls": []}),
        json.dumps(["a list"]),
    ],
)
def test_one_retry_after_a_bad_reply(
    run: Callable[..., FakeRun], client: ClaudeCLIClient, bad: str
) -> None:
    good = json.dumps({"tool_calls": [{"name": "lookup", "arguments": {"id": "A"}}]})
    fake = run(cli_json(bad), cli_json(good))
    resp = client.complete("s", USER, tools=[LOOKUP])
    assert resp.tool_calls[0].arguments == {"id": "A"}
    assert resp.raw["attempts"] == 2
    assert (resp.usage.input_tokens, resp.usage.output_tokens) == (230, 14)  # both calls
    retry_prompt = fake.calls[1]["input"]
    assert bad in retry_prompt and "not valid" in retry_prompt


def test_two_bad_replies_raise(run: Callable[..., FakeRun], client: ClaudeCLIClient) -> None:
    fake = run(cli_json("nope"), cli_json("still nope"))
    with pytest.raises(LLMResponseFormatError):
        client.complete("s", USER, tools=[LOOKUP])
    assert len(fake.calls) == 2


# ------------------------------------------------------------------ failures


def test_timeout(run: Callable[..., FakeRun], client: ClaudeCLIClient) -> None:
    run(subprocess.TimeoutExpired(cmd="claude", timeout=30))
    with pytest.raises(LLMTimeoutError, match="30"):
        client.complete("s", USER)


def test_cli_missing(run: Callable[..., FakeRun]) -> None:
    waits: list[float] = []
    client = ClaudeCLIClient(timeout_s=30, binary_retries=2, binary_wait_s=5, sleep=waits.append)
    fake = run(*[FileNotFoundError("claude")] * 3)
    with pytest.raises(LLMBackendError, match="not found .* after 2 retries"):
        client.complete("s", USER)
    assert len(fake.calls) == 3 and waits == [5, 5]


def test_a_cli_updating_itself_is_waited_for(run: Callable[..., FakeRun]) -> None:
    """Phase 5f: missing, then half-written (Exec format error), then back: one good call."""
    waits: list[float] = []
    client = ClaudeCLIClient(timeout_s=30, binary_retries=6, binary_wait_s=10, sleep=waits.append)
    fake = run(FileNotFoundError("claude"), OSError(8, "Exec format error"), cli_json("hi"))
    assert client.complete("s", USER).text == "hi"
    assert len(fake.calls) == 3 and waits == [10, 10]


def test_an_unstartable_cli_is_a_backend_error_not_a_crash(run: Callable[..., FakeRun]) -> None:
    client = ClaudeCLIClient(timeout_s=30, binary_retries=0, sleep=lambda s: None)
    run(OSError(8, "Exec format error"))
    with pytest.raises(LLMBackendError, match="can't start"):
        client.complete("s", USER)


@pytest.mark.parametrize(
    ("message", "error"),
    [
        ("Claude AI usage limit reached|1763337600", LLMUsageLimitError),
        ("You've hit your usage limit · resets 5pm", LLMUsageLimitError),
        ("API Error: 429 rate_limit_error", LLMUsageLimitError),
        ("Invalid API key · Please run /login", LLMAuthError),
        ("Not logged in · Please run /login", LLMAuthError),
        ("OAuth token has expired. Please obtain a new token", LLMAuthError),
        ("API Error: 500 Internal server error", LLMBackendError),
    ],
)
def test_cli_errors_are_classified(
    run: Callable[..., FakeRun], client: ClaudeCLIClient, message: str, error: type[Exception]
) -> None:
    failed = subprocess.CompletedProcess(["claude"], 1, stdout=cli_json(message, is_error=True))
    run(failed)
    with pytest.raises(error) as info:
        client.complete("s", USER)
    assert type(info.value) is error


def test_error_reported_on_stderr_only(
    run: Callable[..., FakeRun], client: ClaudeCLIClient
) -> None:
    run(subprocess.CompletedProcess(["claude"], 1, stdout="", stderr="Not logged in"))
    with pytest.raises(LLMAuthError):
        client.complete("s", USER)


def test_unparseable_cli_output(run: Callable[..., FakeRun], client: ClaudeCLIClient) -> None:
    run("<html>not json</html>")
    with pytest.raises(LLMBackendError, match="JSON"):
        client.complete("s", USER)


def test_errors_never_leak_environment_values(
    run: Callable[..., FakeRun], client: ClaudeCLIClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HARNESS_ANTHROPIC_API_KEY", SECRET)
    run(subprocess.CompletedProcess(["claude"], 1, stdout="", stderr="boom " * 500))
    with pytest.raises(LLMBackendError) as info:
        client.complete("s", USER)
    assert SECRET not in str(info.value)
    assert len(str(info.value)) < 600  # CLI output is truncated in messages


# ------------------------------------------------------------------ concurrency and config


def test_concurrency_cap(run: Callable[..., FakeRun], monkeypatch: pytest.MonkeyPatch) -> None:
    claude_cli.reset_concurrency_limits()
    active, peak, lock = [0], [0], threading.Lock()

    def slow(call: dict[str, Any]) -> None:
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1

    run(*[cli_json("ok") for _ in range(8)], on_call=slow)
    client = ClaudeCLIClient.from_env({"HARNESS_LLM_MAX_CONCURRENCY": "2"})
    threads = [threading.Thread(target=client.complete, args=("s", USER)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak[0] == 2


def test_from_env_defaults_and_validation() -> None:
    assert ClaudeCLIClient.from_env({}).max_concurrency == 2
    assert ClaudeCLIClient.from_env({"HARNESS_LLM_MAX_CONCURRENCY": " "}).max_concurrency == 2
    assert ClaudeCLIClient.from_env({"HARNESS_LLM_MAX_CONCURRENCY": "4"}).max_concurrency == 4
    for bad in ("0", "-1", "two", "1.5"):
        with pytest.raises(ValueError, match="HARNESS_LLM_MAX_CONCURRENCY"):
            ClaudeCLIClient.from_env({"HARNESS_LLM_MAX_CONCURRENCY": bad})
