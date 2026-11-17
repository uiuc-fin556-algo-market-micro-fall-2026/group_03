"""Tool layer: the only way agents touch data (CLAUDE.md rule 1). See phase-2.md §2b."""

from __future__ import annotations

from collections.abc import Sequence

from harness.tools import (
    analysis,
    control,
    knowledge,
    market,
    planning,
    reporting,
    research,
    target,
    verify,
)
from harness.tools.context import ToolContext
from harness.tools.permissions import ROLE_PERMISSIONS
from harness.tools.registry import DEFAULT_MAX_RESULT_CHARS, Registry, Tool, ToolResult

ALL_TOOLS: tuple[Tool, ...] = (
    *market.TOOLS,
    *target.TOOLS,
    *research.TOOLS,
    *knowledge.TOOLS,
    *planning.TOOLS,
    *reporting.TOOLS,
    *control.TOOLS,
    *analysis.TOOLS,  # phase 4a
    *verify.TOOLS,  # phase 4d
)


def default_registry(
    *, replace: Sequence[Tool] = (), max_result_chars: int = DEFAULT_MAX_RESULT_CHARS
) -> Registry:
    """Every phase-2 tool with the phase-2 role permissions.

    ``replace`` swaps in run-bound variants of registered tools by name (e.g. ``submit_report``
    bound to one draft's footnote ids). A name that is not registered is an error.
    """
    names = {t.name for t in ALL_TOOLS}
    unknown = sorted({t.name for t in replace} - names)
    if unknown:
        raise ValueError(f"cannot replace unregistered tool(s) {unknown}")
    swap = {t.name: t for t in replace}
    tools = [swap.get(t.name, t) for t in ALL_TOOLS]
    return Registry(tools, ROLE_PERMISSIONS, max_result_chars=max_result_chars)


__all__ = ["ALL_TOOLS", "Registry", "Tool", "ToolContext", "ToolResult", "default_registry"]
