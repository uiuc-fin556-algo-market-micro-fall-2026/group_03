"""Load the role prompt files and fill their ``{{scenario}}`` and ``{{context}}`` blocks.

Prompt files are generic (no domain words); the scenario and the context built by code fill in
the specifics. Filling is plain string replacement in one pass, so braces inside the values are
never interpreted.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"
ADDENDA_DIR = PROMPT_DIR / "addenda"  # 7c v2: optional sections appended to a prompt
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


def load_addendum(name: str) -> str:
    path = ADDENDA_DIR / f"{name}.md"
    if not path.is_file():
        raise ValueError(f"no prompt addendum {name!r}")
    text = path.read_text(encoding="utf-8")
    if _PLACEHOLDER.search(text):
        raise ValueError(f"{path.name}: an addendum has no placeholders")
    return text


def render(role: str, *, scenario: str, context: str, addenda: Sequence[str] = ()) -> str:
    """The role's system prompt with both blocks filled. Empty blocks are an error.

    ``addenda`` names sections of ``prompts/addenda/`` appended after the filled template (7c
    v2); with none, the prompt is exactly the template's.
    """
    values = {"scenario": scenario, "context": context}
    for name, value in values.items():
        if not value.strip():
            raise ValueError(f"{name} block is empty")
    template = load_template(role)
    text = _PLACEHOLDER.sub(lambda m: values[m.group(1)], template)
    return text + "".join(load_addendum(a) for a in addenda)
