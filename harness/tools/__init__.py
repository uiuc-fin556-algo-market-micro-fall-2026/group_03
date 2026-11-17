"""Tool layer: the only way agents touch data (CLAUDE.md rule 1). See phase-2.md §2b."""

from __future__ import annotations

from harness.tools import control, knowledge, market, planning, research, target
from harness.tools.context import ToolContext
from harness.tools.permissions import ROLE_PERMISSIONS
from harness.tools.registry import DEFAULT_MAX_RESULT_CHARS, Registry, Tool, ToolResult

ALL_TOOLS: tuple[Tool, ...] = (
    *market.TOOLS,
    *target.TOOLS,
    *research.TOOLS,
    *knowledge.TOOLS,
    *planning.TOOLS,
    *control.TOOLS,
)


def default_registry(*, max_result_chars: int = DEFAULT_MAX_RESULT_CHARS) -> Registry:
    """Every phase-2 tool with the phase-2 role permissions."""
    return Registry(ALL_TOOLS, ROLE_PERMISSIONS, max_result_chars=max_result_chars)


__all__ = ["ALL_TOOLS", "Registry", "Tool", "ToolContext", "ToolResult", "default_registry"]
