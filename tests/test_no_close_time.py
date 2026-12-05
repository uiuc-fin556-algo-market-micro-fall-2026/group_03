"""7c v3: no agent sees a contract's scheduled close time (``resolves_at``).

A real market closes when its outcome is called, so its close time hints at the result. It may
reach agents neither through a tool's output schema nor through any prompt or tool result in a
replay. (``resolved_at`` and ``resolution`` are shown only once public; the data interface hides
them before.)
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
FORBIDDEN = ("resolves_at", "close_time", "closes_at")


def _keys(schema: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(schema, dict):
        out |= set(schema.get("properties", {}))
        for v in schema.values():
            out |= _keys(v)
    elif isinstance(schema, list):
        for v in schema:
            out |= _keys(v)
    return out


def test_no_tool_output_has_a_close_time_field() -> None:
    from harness.tools import default_registry

    tools = list(default_registry()._tools.values())  # noqa: SLF001 (every registered tool)
    assert len(tools) > 20
    for tool in tools:
        keys = _keys(tool.output_model.model_json_schema())
        assert not keys & set(FORBIDDEN), (tool.name, keys & set(FORBIDDEN))


def test_search_markets_shows_no_close_time(monkeypatch: pytest.MonkeyPatch) -> None:
    from harness.data.filestore import FileStoreAdapter
    from harness.tools.market import SearchIn, search_markets

    data = FileStoreAdapter(REPO / "tests/fixtures/mini_dataset")
    as_of = datetime(2026, 11, 3, 12, tzinfo=UTC)
    ctx: Any = type("Ctx", (), {"data": data})()
    out = search_markets(SearchIn(query=""), ctx, as_of).model_dump(mode="json")
    assert out["contracts"]
    text = json.dumps(out)
    assert not any(k in text for k in FORBIDDEN)
    for c in data.markets.list_contracts(as_of=data.manifest.coverage_end):
        if c.resolved_at is None or c.resolved_at > as_of:
            assert c.resolves_at.isoformat().replace("+00:00", "") not in text


def test_a_replay_never_shows_an_unresolved_close_time(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    sys.path.insert(0, str(REPO / "tests" / "agents"))
    sys.path.insert(0, str(REPO / "tests" / "runtime"))
    from scripted import ScriptedLLM
    from test_replay import replay

    from harness.data.filestore import FileStoreAdapter
    from harness.llm.client import FakeLLM, LLMRequest, LLMResponse

    monkeypatch.chdir(REPO)
    roles = ScriptedLLM("mini_synthetic.yaml")
    # the planner also searches the markets first, so a contract listing reaches a prompt
    roles.turns["planner#1"] = [[{"search_markets": {"query": ""}}], *roles.turns["planner#1"]]
    seen: list[str] = []

    def answer(req: LLMRequest) -> LLMResponse:
        seen.append(req.model_dump_json())
        return roles(req)

    replay(tmp_path_factory.mktemp("close") / "run", llm=FakeLLM(answer))
    text = "\n".join(seen)
    assert "opens_at" in text  # the listing (a ContractRow) reached a prompt
    assert not any(k in text for k in FORBIDDEN)
    data = FileStoreAdapter(REPO / "tests/fixtures/mini_dataset")
    unresolved = [
        c
        for c in data.markets.list_contracts(as_of=data.manifest.coverage_end)
        if c.resolved_at is None
    ]
    assert unresolved  # GOV_XX never resolves in the mini fixture
    # a request made before the close must not contain it (a step at that very hour may show it
    # as its own current time, which is no leak)
    now = re.compile(r"Current time \(as_of\): (\S+?)\\n")
    checked = 0
    for req in seen:
        m = now.search(req)
        if m is None:
            continue
        at = datetime.fromisoformat(m.group(1))
        for c in unresolved:
            if at >= c.resolves_at:
                continue
            checked += 1
            for form in (c.resolves_at.isoformat(), c.resolves_at.strftime("%Y-%m-%dT%H:%M:%SZ")):
                assert form not in req, (c.contract_id, form, at)
    assert checked > 0


def test_market_reads_follow_the_evidence_contracts() -> None:
    """7c v3: analysts and researchers read market prices only in a scenario with evidence
    contracts; every other scenario keeps v2.2's permissions."""
    from harness.tools import default_registry
    from harness.tools.permissions import MARKET_READ_ROLES, MARKET_READ_TOOLS

    plain, reads = default_registry(), default_registry(market_reads=True)
    for role in MARKET_READ_ROLES:
        names = {t.name for t in reads.list_tools(role)}
        assert set(MARKET_READ_TOOLS) <= names
        assert not set(MARKET_READ_TOOLS) & {t.name for t in plain.list_tools(role)}
    assert {t.name for t in reads.list_tools("planner")} == {
        t.name for t in plain.list_tools("planner")
    }
