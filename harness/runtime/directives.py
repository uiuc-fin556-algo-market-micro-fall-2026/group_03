"""Orchestrator directives (phase-3.md §3c; design §8).

One Pydantic model per kind. Every directive has a short ``reason``. The orchestrator acts only
through directives; :class:`DirectiveExecutor` (below) validates each one against the run's
state before acting, and logs every directive, executed or rejected.

Schema rules (shape only; state rules are the executor's):

- ``spawn``: ``role`` is ``stance_researcher`` (needs ``actor_id``), ``impact_analyst`` (needs
  ``outcome_id`` and at least one of ``target_ids``) or ``planner`` (no scope). The reporter
  (3d), market attributor and verifiers (phase 4) are not spawnable yet.
- ``rerun``: exactly one of ``instance_id`` or ``estimate_id`` (refresh one estimate).
- ``grant_tool``: never for a tool in :data:`NEVER_GRANTABLE` (checked by the executor, so the
  rejection reaches the orchestrator as a reason).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from harness.core.models import NonBlankStr

MAX_REASON_CHARS = 500
SPAWNABLE_ROLES: tuple[str, ...] = ("stance_researcher", "impact_analyst", "planner")

# Role-exclusive outputs: granting one would let a role speak for another (the plan, the report,
# the orchestrator's own directives). Phase 4 adds ``read_sibling_trail`` for independent
# double-estimate instances (docs/decisions.md "Directives and orchestrators").
NEVER_GRANTABLE: frozenset[str] = frozenset({"submit_plan", "submit_report", "submit_directives"})


def _short(value: str) -> str:
    if len(value) > MAX_REASON_CHARS:
        raise ValueError(f"reason must be at most {MAX_REASON_CHARS} characters")
    return value


Reason = Annotated[NonBlankStr, AfterValidator(_short)]


class _Directive(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: Reason


class Spawn(_Directive):
    kind: Literal["spawn"] = "spawn"
    role: Literal["stance_researcher", "impact_analyst", "planner"]
    actor_id: NonBlankStr | None = None
    outcome_id: NonBlankStr | None = None
    target_ids: list[NonBlankStr] = Field(default_factory=list)
    notes: str | None = None

    @model_validator(mode="after")
    def _scope(self) -> Self:
        has_actor, has_cell = self.actor_id is not None, bool(self.outcome_id or self.target_ids)
        if self.role == "stance_researcher" and (not has_actor or has_cell):
            raise ValueError("a stance_researcher needs actor_id and nothing else as its scope")
        if self.role == "impact_analyst" and (
            has_actor or self.outcome_id is None or not self.target_ids
        ):
            raise ValueError("an impact_analyst needs outcome_id and target_ids as its scope")
        if self.role == "planner" and (has_actor or has_cell):
            raise ValueError("a planner has no scope")
        return self


class Fire(_Directive):
    kind: Literal["fire"] = "fire"
    instance_id: NonBlankStr


class Extend(_Directive):
    kind: Literal["extend"] = "extend"
    instance_id: NonBlankStr
    tokens: int = Field(gt=0)


class Redirect(_Directive):
    kind: Literal["redirect"] = "redirect"
    instance_id: NonBlankStr
    instructions: NonBlankStr


class Broadcast(_Directive):
    kind: Literal["broadcast"] = "broadcast"
    message: NonBlankStr


class GrantTool(_Directive):
    kind: Literal["grant_tool"] = "grant_tool"
    instance_id: NonBlankStr
    tool: NonBlankStr


class RevokeTool(_Directive):
    kind: Literal["revoke_tool"] = "revoke_tool"
    instance_id: NonBlankStr
    tool: NonBlankStr


class Rerun(_Directive):
    kind: Literal["rerun"] = "rerun"
    instance_id: NonBlankStr | None = None
    estimate_id: NonBlankStr | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _one_target(self) -> Self:
        if (self.instance_id is None) == (self.estimate_id is None):
            raise ValueError("rerun needs exactly one of instance_id or estimate_id")
        return self


class Escalate(_Directive):
    kind: Literal["escalate"] = "escalate"
    links: list[NonBlankStr] = Field(default_factory=list)


class Noop(_Directive):
    kind: Literal["noop"] = "noop"


Directive = Annotated[
    Spawn | Fire | Extend | Redirect | Broadcast | GrantTool | RevokeTool | Rerun | Escalate | Noop,
    Field(discriminator="kind"),
]
DIRECTIVE_KINDS: tuple[str, ...] = (
    "spawn",
    "fire",
    "extend",
    "redirect",
    "broadcast",
    "grant_tool",
    "revoke_tool",
    "rerun",
    "escalate",
    "noop",
)

_LIST: TypeAdapter[list[Directive]] = TypeAdapter(list[Directive])


class DirectiveList(BaseModel):
    """The input of the orchestrator's ``submit_directives`` tool."""

    model_config = ConfigDict(extra="forbid")

    directives: list[Directive]


def parse_directives(data: str | bytes | Sequence[Any]) -> list[Directive]:
    """Directives from a JSON array (text) or an already-decoded list. Raises ValidationError."""
    if isinstance(data, str | bytes):
        return _LIST.validate_json(data)
    return _LIST.validate_python(list(data))


def directive_list_schema() -> dict[str, Any]:
    """JSON Schema of ``{"directives": [...]}``, for the ``submit_directives`` tool."""
    return DirectiveList.model_json_schema()
