"""No secrets, no environment values, no prompts and no raw LLM replies in any response (5a).

Every GET route (``endpoints.urls``) is called at the run's clock and at an earlier time. Checked:
sentinel secrets set in the environment; every other environment value of 8+ characters (paths,
user names, tokens); the sentinels the fixture LLM put in every reply's free text and backend
details (never stored); and every line of the role prompt files (static instruction text).
Activity and lineage return call summaries only (role, agent, tokens, latency, ok/error, reason).
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from api_run import RAW_DETAIL_SENTINEL, RAW_TEXT_SENTINEL, ROOT
from endpoints import urls
from fastapi.testclient import TestClient

from harness.store import RunStore

# Fake values, low-entropy on purpose so the secret scanner does not mistake them for keys.
SENTINELS = {
    "HARNESS_ANTHROPIC_API_KEY": "sentinel-key-value-not-a-real-key",
    "HARNESS_TEST_SENTINEL_VALUE": "sentinel-env-value-must-not-appear",
}
PROMPTS = ROOT / "harness" / "agents" / "prompts"


def responses(client: TestClient, store: RunStore) -> Iterator[tuple[str, str]]:
    for url in urls(client.app, store):  # type: ignore[arg-type]
        for as_of in (None, "2026-11-03T12:00:00Z"):
            r = client.get(url, params={"as_of": as_of} if as_of else None)
            assert r.status_code in (200, 404, 409), (url, r.status_code, r.text[:300])
            yield url, r.text


@pytest.fixture(scope="module")
def bodies(client: TestClient, store: RunStore) -> list[tuple[str, str]]:
    with pytest.MonkeyPatch.context() as m:
        for k, v in SENTINELS.items():
            m.setenv(k, v)
        return list(responses(client, store))


def test_every_route_was_called(bodies: list[tuple[str, str]]) -> None:
    called = {u for u, _ in bodies}
    assert len(called) >= 2
    assert {"/runs", "/runs/api_test", "/runs/api_test/stream"} <= called  # 5b routes too


def test_no_response_contains_a_secret_or_an_environment_value(
    bodies: list[tuple[str, str]],
) -> None:
    env = dict(os.environ) | SENTINELS
    values = {k: v for k, v in env.items() if len(v) >= 8}
    for url, text in bodies:
        leaked = [k for k, v in values.items() if v in text]
        assert not leaked, f"{url} contains the value of {leaked}"


def test_no_response_contains_a_prompt_or_a_raw_reply(bodies: list[tuple[str, str]]) -> None:
    lines = {
        line.strip()
        for path in PROMPTS.glob("*.md")
        for line in path.read_text(encoding="utf-8").splitlines()
        if len(line.strip()) >= 40
    }
    assert lines
    for url, text in bodies:
        assert RAW_TEXT_SENTINEL not in text, url
        assert RAW_DETAIL_SENTINEL not in text, url
        hits = [line for line in lines if line in text]
        assert not hits, f"{url} contains prompt text: {hits[:2]}"
