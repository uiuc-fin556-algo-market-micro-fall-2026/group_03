"""Operator actions on a running replay (phase-5.md §5d/§5e). Plain code, no LLM.

An operator (the one person at this container; there is no authentication in phase 5, so every
action is recorded as ``by: "user"``) can, on a run started through the API:

- ``budget``: change the run's **per-day** LLM budget (``per_day`` tokens and/or
  ``max_llm_calls_per_day`` calls). ASSUMPTION (docs/decisions.md "Operator actions"): each value
  may go down, or back up, between the per-event cap and the scenario's own value; never past the
  scenario's value (the spec says "change", not "raise").
- ``redirect``: send a ``redirect`` directive to a live role instance through the run's
  :class:`~harness.runtime.directives.DirectiveExecutor`, tagged ``source: user``. The executor's
  own checks apply (verifier instances can't be redirected). There is no operator action that
  grants a tool, so nothing in ``NEVER_GRANTABLE`` can be granted this way.
- ``flag_claim`` / ``withdraw_flag``: flag a claim as wrong (a :class:`ClaimFlag`, which holds every
  estimate citing it out of the forecast; see :mod:`harness.verify.accepted`) or withdraw the flag
  (a new version, ``active=False``).
- ``resolve_escalation`` (phase 5g): accept or reject an escalated version, with a reason (a new
  version of its review; see :mod:`harness.verify.human`). Accept is refused when a code gate
  failed in the escalated review.

The API queues an action in ``control.sqlite``; the replay worker hands it to
:class:`OperatorApplier` at the current replay clock (also while paused). Every action is
validated twice by :func:`check_action`: by the API when it is asked (422) and by the worker
when it applies it (the run may have moved on; the rejection is recorded). An applied action is
written to the run store as a ``user_edit`` event (``evt_operator_<seq>``, payload ``operator``),
so the AI reasoning view and the changelog show it at its ``as_of``. Flags and withdrawals are
routed like any user edit (the planner hears of them; the verifier panel re-reviews and the
forecaster re-weights the affected targets); a budget change and a redirect are recorded only.
A resolved escalation is routed too, but both orchestrators answer it with a code ``noop`` (no
role wakes): the forecaster re-weights its target.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from harness.core.models import (
    Budget,
    Claim,
    ClaimFlag,
    Event,
    GateResult,
    ImpactEstimate,
    NonBlankStr,
    Verification,
)
from harness.runtime.directives import VERIFIER_ROLES, DirectiveExecutor, Reason, Redirect
from harness.runtime.instances import RoleRegistry
from harness.store import EscalationRecord, RunStore, StoreView
from harness.verify.accepted import claim_flags, latest_review, verification_id
from harness.verify.human import check_resolution, escalation_state, verdict_review

MAX_INSTRUCTIONS = 2000
ROUTED: frozenset[str] = frozenset({"flag_claim", "withdraw_flag", "resolve_escalation"})


class _Action(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    reason: Reason


class BudgetChange(_Action):
    action: Literal["budget"] = "budget"
    per_day: int | None = Field(default=None, gt=0)
    max_llm_calls_per_day: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.per_day is None and self.max_llm_calls_per_day is None:
            raise ValueError("give per_day and/or max_llm_calls_per_day")
        return self


class RedirectRole(_Action):
    action: Literal["redirect"] = "redirect"
    instance_id: NonBlankStr
    instructions: Annotated[NonBlankStr, Field(max_length=MAX_INSTRUCTIONS)]


class FlagClaim(_Action):
    action: Literal["flag_claim"] = "flag_claim"
    claim_id: NonBlankStr


class WithdrawFlag(_Action):
    action: Literal["withdraw_flag"] = "withdraw_flag"
    claim_id: NonBlankStr


class ResolveEscalation(_Action):
    action: Literal["resolve_escalation"] = "resolve_escalation"
    escalation_id: Annotated[str, Field(pattern=r"^esc_\S+$")]
    decision: Literal["accept", "reject"]


OperatorAction = Annotated[
    BudgetChange | RedirectRole | FlagClaim | WithdrawFlag | ResolveEscalation,
    Field(discriminator="action"),
]
ACTION: TypeAdapter[OperatorAction] = TypeAdapter(OperatorAction)


def parse_action(data: dict[str, Any]) -> OperatorAction:
    return ACTION.validate_python(data)


# ------------------------------------------------------------------ the budget in force


def operator_events(view: StoreView) -> list[Event]:
    """Every applied operator action visible in ``view``, oldest first."""
    found = [e for e in view.query(Event, kind="user_edit") if "operator" in e.payload]
    return sorted(found, key=lambda e: (e.created_at, e.payload["operator"].get("seq", 0)))


def budget_in_force(scenario: Budget, view: StoreView) -> Budget:
    """The scenario's budget with every applied ``budget`` action up to the view's time."""
    out = scenario
    for e in operator_events(view):
        op = e.payload["operator"]
        if op.get("action") != "budget":
            continue
        upd = {k: op[k] for k in ("per_day", "max_llm_calls_per_day") if op.get(k) is not None}
        out = Budget.model_validate({**out.model_dump(), **upd})
    return out


# ------------------------------------------------------------------ validation


def check_action(
    a: OperatorAction,
    *,
    view: StoreView,
    registry: RoleRegistry,
    scenario: Budget,
    current: Budget,
    escalations: Sequence[EscalationRecord] = (),
) -> list[str]:
    """Why ``a`` can't be applied now (empty: it can). Pure: reads only. ``escalations``: the
    run's escalations visible at the view's time (for ``resolve_escalation``)."""
    if isinstance(a, ResolveEscalation):
        esc = find_escalation(escalations, a.escalation_id)
        if esc is None:
            return [f"no escalation {a.escalation_id!r} in this run at this time"]
        return check_resolution(escalation_state(view, esc), a.escalation_id, a.decision)
    if isinstance(a, BudgetChange):
        errs = []
        pairs = (
            ("per_day", a.per_day, current.per_event, scenario.per_day, "tokens"),
            (
                "max_llm_calls_per_day",
                a.max_llm_calls_per_day,
                current.max_llm_calls_per_event,
                scenario.max_llm_calls_per_day,
                "calls",
            ),
        )
        for name, value, floor, ceiling, unit in pairs:
            if value is None:
                continue
            if value > ceiling:
                errs.append(
                    f"{name} {value} is above the scenario's limit of {ceiling} {unit}; "
                    "an operator can lower the budget or restore it, not raise it past the "
                    "scenario file"
                )
            elif value < floor:
                errs.append(f"{name} {value} is below the per-event cap of {floor} {unit}")
        return errs
    if isinstance(a, RedirectRole):
        inst = registry.get(a.instance_id)
        if inst is None:
            return [f"no role instance {a.instance_id!r} in this run"]
        if inst.status != "live":
            return [f"{a.instance_id} has been fired"]
        if inst.role in VERIFIER_ROLES:
            return [f"{a.instance_id} is run by the verifier panel and can't be redirected"]
        return []
    claim = view.get(a.claim_id)
    if not isinstance(claim, Claim):
        return [f"no claim {a.claim_id!r} at this time"]
    active = a.claim_id in claim_flags(view)
    if isinstance(a, FlagClaim) and active:
        return [f"{a.claim_id} is already flagged"]
    if isinstance(a, WithdrawFlag) and not active:
        return [f"{a.claim_id} has no active flag to withdraw"]
    return []


def find_escalation(
    escalations: Sequence[EscalationRecord], escalation_id: str
) -> EscalationRecord | None:
    return next((e for e in escalations if e.id == escalation_id), None)


def describe(a: OperatorAction) -> str:
    """The event's description, shown in the AI reasoning view and the changelog."""
    if isinstance(a, ResolveEscalation):
        words = "accepted" if a.decision == "accept" else "rejected"
        return f"Operator {words} escalation {a.escalation_id}: {a.reason[:160]}"
    if isinstance(a, BudgetChange):
        parts = []
        if a.per_day is not None:
            parts.append(f"{a.per_day:,} tokens")
        if a.max_llm_calls_per_day is not None:
            parts.append(f"{a.max_llm_calls_per_day:,} LLM calls")
        return f"Operator set the per-day budget to {' and '.join(parts)}"
    if isinstance(a, RedirectRole):
        return f"Operator redirected {a.instance_id}: {a.instructions[:160]}"
    if isinstance(a, FlagClaim):
        return f"Operator flagged {a.claim_id} as wrong: {a.reason[:160]}"
    return f"Operator withdrew the flag on {a.claim_id}: {a.reason[:160]}"


def citing(view: StoreView, claim_id: str) -> list[ImpactEstimate]:
    """The latest estimates that cite ``claim_id`` (proposals, not verifier estimates)."""
    return [
        e
        for e in view.query(ImpactEstimate)
        if claim_id in e.claim_ids and e.created_by is not None
    ]


# ------------------------------------------------------------------ applying (in the worker)


@dataclass(frozen=True)
class Applied:
    status: Literal["applied", "rejected"]
    errors: tuple[str, ...] = ()
    event_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


class OperatorApplier:
    """Applies operator actions inside a running replay, at the replay clock it is given."""

    def __init__(
        self,
        store: RunStore,
        *,
        executor: DirectiveExecutor,
        meter: Any,  # LayeredBudgetMeter: ``budget`` and ``set_budget``
        scenario_budget: Budget,
        publish: Callable[[list[Event]], Awaitable[None]],
    ) -> None:
        self._store = store
        self._executor = executor
        self._meter = meter
        self._scenario_budget = scenario_budget
        self._publish = publish

    def has_event(self, event_id: str) -> bool:
        return isinstance(self._store.objects.get(event_id), Event)

    async def apply(self, seq: int, a: OperatorAction, at: datetime) -> Applied:
        view = self._store.objects.as_of(at)
        escalations = [e for e in self._store.logs.escalations() if e.created_at <= at]
        errs = check_action(
            a,
            view=view,
            registry=self._executor.registry,
            scenario=self._scenario_budget,
            current=self._meter.budget,
            escalations=escalations,
        )
        if errs:
            return Applied("rejected", tuple(errs))
        targets: list[str] = []
        if isinstance(a, FlagClaim | WithdrawFlag):
            targets = sorted({e.target_id for e in citing(view, a.claim_id)})
        state = None
        if isinstance(a, ResolveEscalation):
            esc = find_escalation(escalations, a.escalation_id)
            state = escalation_state(view, esc) if esc is not None else None
            assert state is not None and state.review is not None  # checked above
            targets = [state.review.target_id]
        event = Event(
            id=f"evt_operator_{seq:04d}",
            created_at=at,
            kind="user_edit",
            occurred_at=at,
            payload={
                "description": describe(a),
                "changes": {},
                "targets": targets,
                "operator": {"seq": seq, "by": "user", **a.model_dump(mode="json")},
            },
        )
        self._store.objects.put(event)
        details: dict[str, Any] = {}
        if isinstance(a, BudgetChange):
            upd = {
                k: v
                for k, v in (
                    ("per_day", a.per_day),
                    ("max_llm_calls_per_day", a.max_llm_calls_per_day),
                )
                if v is not None
            }
            new = Budget.model_validate({**self._meter.budget.model_dump(), **upd})
            self._meter.set_budget(new)
            details = {"budget": new.model_dump(include={"per_day", "max_llm_calls_per_day"})}
        elif isinstance(a, RedirectRole):
            [o] = self._executor.execute(
                [Redirect(reason=a.reason, instance_id=a.instance_id, instructions=a.instructions)],
                event=event,
                round=1,
                source="user",
            )
            if o.status != "executed":
                return Applied("rejected", o.errors, event.id)
        elif isinstance(a, ResolveEscalation):
            assert state is not None
            v = verdict_review(
                view,
                state,
                decision=a.decision,
                reason=a.reason,
                esc_id=a.escalation_id,
                event_id=event.id,
                at=at,
            )
            self._store.objects.put(v)
            details = {
                "subject": f"{state.subject_id}@v{state.subject_version}",
                "review": f"{v.id}@v{v.version}",
                "outcome": v.outcome,
            }
        else:
            details = {"held": self._flag(a, event, view, at)}
        if a.action in ROUTED:
            await self._publish([event])
        return Applied("applied", (), event.id, details)

    def _flag(
        self, a: FlagClaim | WithdrawFlag, event: Event, view: StoreView, at: datetime
    ) -> list[str]:
        fid = ClaimFlag.id_for(a.claim_id)
        prev = self._store.objects.get(fid)
        active = isinstance(a, FlagClaim)
        if isinstance(prev, ClaimFlag):
            flag = prev.next_version(
                created_at=at, active=active, reason=a.reason, event_id=event.id
            )
        else:
            flag = ClaimFlag(
                id=fid, created_at=at, claim_id=a.claim_id, reason=a.reason, event_id=event.id
            )
        self._store.objects.put(flag)
        if not active:
            return []
        # mark the citing estimates for re-verification: a non-final review, so the panel
        # reviews them again at the event (the operator_flag gate fails them while flagged)
        held = []
        for est in citing(view, a.claim_id):
            last = latest_review(view, est.id, est.version)
            why = f"cites {a.claim_id}, flagged as wrong by the operator: {a.reason}"
            gate = GateResult(
                gate="operator_flag",
                kind="code",
                status="fail",
                reasons=[why],
                details={"operator_marker": True},  # not a review: the panel's streaks skip it
            )
            if isinstance(last, Verification):
                v = last.next_version(
                    created_at=at,
                    as_of=at,
                    event_id=event.id,
                    gates=[gate],
                    outcome="revise",
                    reasons=[why],
                    llm_calls=0,
                    rerun_llm_calls=0,
                )
            else:
                v = Verification(
                    id=verification_id(est.id),
                    created_at=at,
                    subject_id=est.id,
                    subject_version=est.version,
                    subject_kind="estimate",
                    target_id=est.target_id,
                    outcome_id=est.outcome_id,
                    proposed_by=est.created_by,
                    as_of=at,
                    event_id=event.id,
                    change="first",
                    gates=[gate],
                    outcome="revise",
                    reasons=[why],
                )
            self._store.objects.put(v)
            held.append(est.id)
        return held
