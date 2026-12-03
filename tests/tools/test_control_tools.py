"""declare_done, report_to_orchestrator, analog_search, and the default registry."""

from __future__ import annotations

import json
import re

import pytest

from harness.core.models import Claim, ImpactEstimate
from harness.tools import ALL_TOOLS, default_registry
from harness.tools.context import ToolContext
from harness.tools.permissions import PHASE_2_TOOLS, ROLE_PERMISSIONS
from harness.tools.registry import Registry

DOMAIN_WORDS = re.compile(r"election|senate|house|candidate|party", re.IGNORECASE)


@pytest.fixture
def reg() -> Registry:
    return default_registry()


def test_declare_done_returns_the_done_flag(reg: Registry, ctx: ToolContext) -> None:
    res = reg.call("stance_researcher", "declare_done", {"summary": "profile built"}, ctx)
    assert res.ok and res.result == {"done": True, "summary": "profile built"}
    assert reg.call("planner", "declare_done", {}, ctx).result == {"done": True, "summary": None}


def test_report_to_orchestrator_only_logs(reg: Registry, ctx: ToolContext) -> None:
    res = reg.call("impact_analyst", "report_to_orchestrator", {"message": "found a conflict"}, ctx)
    assert res.ok and res.result is not None and res.result["delivered"] is False
    [rec] = ctx.store.logs.tool_calls(tool="report_to_orchestrator")
    assert rec.args == {"message": "found a conflict"}
    assert ctx.store.objects.query(Claim) == [] and ctx.store.objects.query(ImpactEstimate) == []


def test_analog_search_is_empty_in_this_phase(reg: Registry, ctx: ToolContext) -> None:
    res = reg.call("impact_analyst", "analog_search", {"query": "permits"}, ctx)
    assert res.ok and res.result is not None and res.result["analogs"] == []


# ------------------------------------------------------------------ default registry


def test_default_registry_holds_exactly_the_phase_2_tools(reg: Registry) -> None:
    assert sorted(reg.tool_names) == sorted(PHASE_2_TOOLS)


@pytest.mark.parametrize("role", sorted(ROLE_PERMISSIONS))
def test_each_role_lists_exactly_its_tools(reg: Registry, role: str) -> None:
    assert {s.name for s in reg.list_tools(role)} == ROLE_PERMISSIONS[role]


def test_every_schema_is_a_closed_json_object() -> None:
    for tool in ALL_TOOLS:
        spec = tool.spec()
        assert spec.input_schema["type"] == "object", tool.name
        assert spec.input_schema.get("additionalProperties") is False, tool.name
        json.dumps(spec.input_schema)  # serialisable


def test_tool_texts_are_generic() -> None:
    """Descriptions and schemas go into every prompt; they carry no domain words."""
    for tool in ALL_TOOLS:
        spec = tool.spec()
        text = spec.description + json.dumps(spec.input_schema)
        assert not DOMAIN_WORDS.search(text), (spec.name, DOMAIN_WORDS.findall(text))


def test_tools_held_by_no_role() -> None:
    """Every registered tool is held by some role since 4b (the attributor took the rest), except
    the 7c v2 exposure tool, which a scenario grants only with research.exposure_reasoning."""
    from harness.tools.permissions import EXPOSURE_TOOL

    held = set().union(*ROLE_PERMISSIONS.values())
    assert set(PHASE_2_TOOLS) - held == {EXPOSURE_TOOL}


def test_forbidden_tool_on_the_default_registry_is_denied_and_logged(
    reg: Registry, ctx: ToolContext
) -> None:
    res = reg.call("planner", "write_claim", {}, ctx)
    assert res.error is not None and res.error.code == "permission_denied"
    [rec] = ctx.store.logs.tool_calls()
    assert rec.role == "planner" and rec.tool == "write_claim" and not rec.ok
