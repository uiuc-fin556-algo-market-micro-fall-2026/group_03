"""``submit_verdict``: the reasoning reviewer's only output (phase-4.md §4d). Stores nothing.

The verifier panel reads the verdict from the role's last ``submit_verdict`` result. ``revise``
needs at least one specific objection. ``conflicting_claim_ids`` names cited claims that contradict
each other; code decides whether they are high-confidence enough to escalate.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Self

from pydantic import Field, model_validator

from harness.core.models import NonBlankStr
from harness.tools.context import ToolContext
from harness.tools.registry import Tool, ToolInput, ToolOutput

MAX_OBJECTIONS = 8


class VerdictIn(ToolInput):
    verdict: Literal["pass", "revise"]
    objections: list[NonBlankStr] = Field(
        default_factory=list,
        max_length=MAX_OBJECTIONS,
        description="Specific problems in the reasoning; required for 'revise'.",
    )
    conflicting_claim_ids: list[NonBlankStr] = Field(
        default_factory=list, description="Cited claims that contradict each other, if any."
    )

    @model_validator(mode="after")
    def _objections(self) -> Self:
        if self.verdict == "revise" and not self.objections:
            raise ValueError("a 'revise' verdict needs at least one objection")
        return self


class VerdictOut(ToolOutput):
    verdict: Literal["pass", "revise"]
    objections: list[str]
    conflicting_claim_ids: list[str]


def submit_verdict(args: VerdictIn, ctx: ToolContext, as_of: datetime) -> VerdictOut:
    return VerdictOut(
        verdict=args.verdict,
        objections=list(args.objections),
        conflicting_claim_ids=list(args.conflicting_claim_ids),
    )


TOOLS = [
    Tool(
        "submit_verdict",
        "Give your verdict on the estimate's reasoning: 'pass', or 'revise' with specific "
        "objections. Name cited claims that contradict each other in conflicting_claim_ids.",
        VerdictIn,
        VerdictOut,
        submit_verdict,
    ),
]
