"""Load the role prompt files and fill their ``{{scenario}}`` and ``{{context}}`` blocks.

Prompt files are generic (no domain words); the scenario and the context built by code fill in
the specifics. Filling is plain string replacement in one pass, so braces inside the values are
never interpreted.
"""

from __future__ import annotations

import re
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"
ROLES: tuple[str, ...] = (
    "planner",
    "stance_researcher",
    "impact_analyst",
    "reporter",
    "orchestrator",  # phase 3: directives only, no research tools
    "reporter_changelog",  # phase 3d: the reporter's prompt for a changelog entry
    "market_attributor",  # phase 4b
    "independent_analyst",  # phase 4d: the independent double estimate
    "reasoning_reviewer",  # phase 4d: the reasoning-chain judge
)
_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")
_REQUIRED = ("scenario", "context")


def load_template(role: str) -> str:
    path = PROMPT_DIR / f"{role}.md"
    if role not in ROLES or not path.is_file():
        raise ValueError(f"no prompt for role {role!r}")
    text = path.read_text(encoding="utf-8")
    names = _PLACEHOLDER.findall(text)
    if sorted(names) != sorted(_REQUIRED):
        raise ValueError(f"{path.name}: placeholders must be exactly {_REQUIRED}, found {names}")
    return text


def render(role: str, *, scenario: str, context: str) -> str:
    """The role's system prompt with both blocks filled. Empty blocks are an error."""
    values = {"scenario": scenario, "context": context}
    for name, value in values.items():
        if not value.strip():
            raise ValueError(f"{name} block is empty")
    template = load_template(role)
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], template)
