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

import json
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, Literal, Protocol, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from harness.core.models import (
    ActorProfile,
    Budget,
    DriverMarket,
    Event,
    ImpactEstimate,
    ImpactTarget,
    NonBlankStr,
    Outcome,
    VersionedModel,
)
from harness.core.scope import outcome_scope, scopes
from harness.runtime.instances import RoleInstance, RoleRegistry
from harness.runtime.sources import iso
from harness.store import DirectiveRecord, EscalationRecord, RunStore, StoreView
from harness.store.logs import DirectiveSource
from harness.tools.registry import Registry

MAX_REASON_CHARS = 500
SPAWNABLE_ROLES: tuple[str, ...] = (
    "stance_researcher",
    "impact_analyst",
    "planner",
    "market_attributor",  # phase 4b: one instance per driver (scope contract_id)
)

# Role-exclusive outputs: granting one would let a role speak for another (the plan, the report,
# the orchestrator's own directives). Phase 4 adds ``read_sibling_trail`` for independent
# double-estimate instances (docs/decisions.md "Directives and orchestrators").
NEVER_GRANTABLE: frozenset[str] = frozenset(
    {
        "submit_plan",
        "submit_report",
        "submit_changelog",
        "submit_directives",
        "write_market_claim",  # 4b: only the attributor attaches claims to market numbers
        "submit_verdict",  # 4d: only the reasoning reviewer gives verdicts
    }
)
# Per role (phase 4d): the independent double estimate must never see the first analyst's work
# (design §10, docs/decisions.md "Directives and orchestrators" and "Verifier panel").
ROLE_NEVER_GRANTABLE: dict[str, frozenset[str]] = {
    "independent_analyst": frozenset({"read_sibling_trail"}),
}
# Instances run by the verifier panel: the orchestrator may fire them, nothing else.
VERIFIER_ROLES: frozenset[str] = frozenset({"independent_analyst", "reasoning_reviewer"})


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
    role: Literal["stance_researcher", "impact_analyst", "planner", "market_attributor"]
    actor_id: NonBlankStr | None = None
    outcome_id: NonBlankStr | None = None
    target_ids: list[NonBlankStr] = Field(default_factory=list)
    contract_id: NonBlankStr | None = None  # market_attributor: its driver
    notes: str | None = None

    @model_validator(mode="after")
    def _scope(self) -> Self:
        has_actor, has_cell = self.actor_id is not None, bool(self.outcome_id or self.target_ids)
        has_driver = self.contract_id is not None
        if self.role == "market_attributor":
            if not has_driver or has_actor or has_cell:
                raise ValueError(
                    "a market_attributor needs contract_id and nothing else as its scope"
                )
            return self
        if has_driver:
            raise ValueError(f"a {self.role} has no contract_id scope")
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


# ================================================================== the executor

SETUP_EVENT_ID = "evt_setup"  # event id of directives that adopt setup-pass instances
MAX_TRAIL_IDS = 20  # written ids quoted back to a rerun


@dataclass(frozen=True)
class InvalidDirective:
    """An item of an orchestrator's output that did not parse; logged as rejected."""

    raw: Any
    errors: list[str]


@dataclass(frozen=True)
class DirectiveOutcome:
    index: int
    kind: str
    status: Literal["executed", "rejected"]
    instance_id: str | None = None
    errors: tuple[str, ...] = ()
    result: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        """JSON-native view, reported back to the orchestrator in the next round."""
        out: dict[str, Any] = {"index": self.index, "kind": self.kind, "status": self.status}
        if self.instance_id is not None:
            out["instance_id"] = self.instance_id
        if self.errors:
            out["errors"] = list(self.errors)
        run = self.result.get("run")
        if run is not None:
            keep = ("status", "summary", "written", "error", "new_actor_ids")
            out["run"] = {k: run[k] for k in keep if run.get(k) is not None}
        return out


class Launcher(Protocol):
    def launch(self, inst: RoleInstance, notes: Sequence[str], as_of: datetime) -> dict[str, Any]:
        """Run one role instance at ``as_of``; return a JSON-native run summary with at least
        ``status``, ``summary`` and ``written``."""
        ...


@dataclass
class _Job:
    index: int
    directive: Spawn | Rerun
    instance: RoleInstance  # a provisional instance for a spawn
    extra_notes: list[str]


def _visible(view: StoreView, object_id: str, kind: type[VersionedModel]) -> bool:
    try:
        return isinstance(view.get(object_id), kind)
    except Exception:  # an id with an unknown prefix is simply not visible
        return False


class DirectiveExecutor:
    """Validates and executes directives for one run. Every directive is logged.

    Within one :meth:`execute` call (one orchestration round), state changes apply immediately
    in order; ``spawn`` and ``rerun`` are validated in order but run after the round's state
    changes, in parallel (``max_concurrency``), and are logged in directive order after them. An
    instance spawned in a round can be addressed from the next round on.

    ASSUMPTIONS (docs/decisions.md "Directives and orchestrators"): a spawned instance's per-run
    token cap is ``Budget.per_event``; ``extend`` may raise it up to ``Budget.per_day`` (real
    per-day accounting is session 3e).
    """

    def __init__(
        self,
        store: RunStore,
        *,
        run_id: str,
        launcher: Launcher,
        registry: Registry,
        budget: Budget,
        max_concurrency: int = 1,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        self._store = store
        self._run_id = run_id
        self._launcher = launcher
        self._tools = registry
        self._budget = budget
        self._max_concurrency = max_concurrency
        self.registry = RoleRegistry.from_store(store, run_id)
        # Set by the replay runner when the day's LLM budget is used up (phase 3e): spawn and
        # rerun are then rejected with this reason, so no LLM role runs until the next day.
        self.roles_disabled: str | None = None

    # ------------------------------------------------------------------ public

    def execute(
        self,
        items: Sequence[Directive | InvalidDirective],
        *,
        event: Event,
        round: int,
        source: DirectiveSource,
        result_note: dict[str, Any] | None = None,
    ) -> list[DirectiveOutcome]:
        """Execute one round's directives. ``result_note`` (e.g. a fallback reason) is added to
        the ``result`` of every directive logged by this call."""
        as_of = event.created_at
        view = self._store.objects.as_of(as_of)
        outcomes: dict[int, DirectiveOutcome] = {}
        jobs: list[_Job] = []
        reserved: dict[str, RoleInstance] = {}  # spawns of this round, by instance id
        scheduled: set[str] = set()  # instances with a rerun this round

        def log(
            index: int,
            d: Directive | InvalidDirective,
            status: Literal["executed", "rejected"],
            *,
            instance_id: str | None = None,
            errors: Sequence[str] = (),
            result: dict[str, Any] | None = None,
        ) -> DirectiveRecord:
            if isinstance(d, InvalidDirective):
                kind = d.raw.get("kind") if isinstance(d.raw, dict) else None
                kind = kind if isinstance(kind, str) and kind.strip() else "invalid"
                if isinstance(d.raw, dict):
                    body = _json_native(d.raw)
                else:
                    body = {"raw": (d.raw if isinstance(d.raw, str) else repr(d.raw))[:500]}
            else:
                kind, body = d.kind, d.model_dump(mode="json", exclude_none=True)
            result = {**(result or {}), **(result_note or {})}
            rec = DirectiveRecord(
                run_id=self._run_id,
                event_id=event.id,
                round=round,
                index=index,
                kind=kind,
                status=status,
                instance_id=instance_id,
                directive=body,
                errors=list(errors),
                result=result,
                source=source,
                created_at=as_of,
            )
            self._store.logs.log_directive(rec)
            self.registry.apply(rec)
            outcomes[index] = DirectiveOutcome(
                index, kind, status, instance_id, tuple(errors), dict(result)
            )
            return rec

        for i, d in enumerate(items):
            if isinstance(d, InvalidDirective):
                log(i, d, "rejected", errors=d.errors or ["invalid directive"])
                continue
            if (
                isinstance(d, Spawn | Rerun)
                and self.roles_disabled is not None
                and not self._is_attributor(d)
            ):
                log(i, d, "rejected", errors=[self.roles_disabled])
                continue
            if isinstance(d, Spawn):
                errs = self._check_spawn(d, view, as_of, reserved)
                if errs:
                    log(i, d, "rejected", errors=errs)
                    continue
                iid = self._next_id(d.role, reserved)
                inst = RoleInstance(
                    instance_id=iid,
                    role=d.role,
                    tools=frozenset(t.name for t in self._tools.list_tools(d.role)),
                    token_cap=self._budget.per_event,
                    actor_id=d.actor_id,
                    outcome_id=d.outcome_id,
                    target_ids=tuple(d.target_ids),
                    contract_id=d.contract_id,
                )
                reserved[iid] = inst
                jobs.append(_Job(i, d, inst, [d.notes] if d.notes else []))
                continue
            if isinstance(d, Rerun):
                target, errs, extra = self._resolve_rerun(d, view, as_of)
                if target is not None and target in scheduled:
                    errs = [f"{target} is already scheduled to run in this round"]
                if errs or target is None:
                    log(i, d, "rejected", instance_id=target, errors=errs)
                    continue
                scheduled.add(target)
                found = self.registry.get(target)
                assert found is not None
                notes = ([d.notes] if d.notes else []) + extra
                jobs.append(_Job(i, d, found, notes))
                continue
            errs = self._check_state_change(d)
            if errs:
                log(i, d, "rejected", instance_id=getattr(d, "instance_id", None), errors=errs)
                continue
            result: dict[str, Any] = {}
            if isinstance(d, Escalate):
                n = len(self._store.logs.escalations(run_id=self._run_id, event_id=event.id))
                esc = EscalationRecord(
                    id=f"esc_{event.id}_{n + 1}",
                    run_id=self._run_id,
                    event_id=event.id,
                    reason=d.reason,
                    links=list(d.links),
                    created_at=as_of,
                )
                self._store.logs.log_escalation(esc)
                result = {"escalation_id": esc.id}
            log(i, d, "executed", instance_id=getattr(d, "instance_id", None), result=result)

        # Role runs, after the round's state changes. A rerun whose instance was fired later in
        # the round does not run.
        runnable: list[tuple[_Job, RoleInstance]] = []
        for job in jobs:
            if isinstance(job.directive, Spawn):
                runnable.append((job, job.instance))
                continue
            current = self.registry.get(job.instance.instance_id)
            if current is None or current.status != "live":
                log(
                    job.index,
                    job.directive,
                    "rejected",
                    instance_id=job.instance.instance_id,
                    errors=[f"{job.instance.instance_id} was fired in this round before it ran"],
                )
                continue
            runnable.append((job, current))

        def go(pair: tuple[_Job, RoleInstance]) -> dict[str, Any]:
            job, inst = pair
            notes = _compose_notes(inst, job.extra_notes)
            try:
                return dict(self._launcher.launch(inst, notes, as_of))
            except Exception as exc:  # a crashing role must not end the event; it is logged
                return {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:500]}

        if self._max_concurrency == 1 or len(runnable) <= 1:
            runs = [go(p) for p in runnable]
        else:
            with ThreadPoolExecutor(max_workers=self._max_concurrency) as pool:
                runs = list(pool.map(go, runnable))
        for (job, inst), run in zip(runnable, runs, strict=True):
            if isinstance(job.directive, Spawn):
                res = {"tools": sorted(inst.tools), "token_cap": inst.token_cap, "run": run}
            else:
                res = {"run": run}
            log(job.index, job.directive, "executed", instance_id=inst.instance_id, result=res)
        return [outcomes[i] for i in sorted(outcomes)]

    def adopt(
        self,
        instance_id: str,
        spawn: Spawn,
        *,
        run: dict[str, Any] | None,
        at: datetime,
        tools: Sequence[str] | None = None,
        token_cap: int | None = None,
    ) -> None:
        """Record an instance of the setup pass (already run) so the loop can address it."""
        if self.registry.get(instance_id) is not None:
            raise ValueError(f"{instance_id} is already registered")
        names = tools if tools is not None else [t.name for t in self._tools.list_tools(spawn.role)]
        result: dict[str, Any] = {
            "tools": sorted(names),
            "token_cap": token_cap if token_cap is not None else self._budget.per_event,
        }
        if run is not None:
            result["run"] = run
        rec = DirectiveRecord(
            run_id=self._run_id,
            event_id=SETUP_EVENT_ID,
            round=1,
            index=0,
            kind="spawn",
            status="executed",
            instance_id=instance_id,
            directive=spawn.model_dump(mode="json", exclude_none=True),
            result=result,
            source="setup",
            created_at=at,
        )
        self._store.logs.log_directive(rec)
        self.registry.apply(rec)

    def register_verifier(
        self,
        instance_id: str,
        role: str,
        *,
        outcome_id: str,
        target_id: str,
        at: datetime,
        event_id: str,
        reason: str,
    ) -> None:
        """Record an instance the verifier panel runs (phase 4d), source ``verifier``.

        It is registered like any instance, so the orchestrator sees it, but the executor rejects
        every directive for it except ``fire``, and ``read_sibling_trail`` is never grantable to
        an independent analyst (:data:`ROLE_NEVER_GRANTABLE`).
        """
        if role not in VERIFIER_ROLES:
            raise ValueError(f"{role} is not a verifier role")
        if self.registry.get(instance_id) is not None:
            raise ValueError(f"{instance_id} is already registered")
        rec = DirectiveRecord(
            run_id=self._run_id,
            event_id=event_id,
            round=1,
            index=0,
            kind="spawn",
            status="executed",
            instance_id=instance_id,
            directive={
                "kind": "spawn",
                "role": role,
                "outcome_id": outcome_id,
                "target_ids": [target_id],
                "reason": reason[:MAX_REASON_CHARS],
            },
            result={
                "tools": sorted(t.name for t in self._tools.list_tools(role)),
                "token_cap": self._budget.per_event,
            },
            source="verifier",
            created_at=at,
        )
        self._store.logs.log_directive(rec)
        self.registry.apply(rec)

    # ------------------------------------------------------------------ checks

    def _next_id(self, role: str, reserved: dict[str, RoleInstance]) -> str:
        return self.registry.next_id(role, also=reserved)

    def _check_spawn(
        self, d: Spawn, view: StoreView, as_of: datetime, reserved: dict[str, RoleInstance]
    ) -> list[str]:
        when = iso(as_of)
        pending = list(reserved.values())
        if d.role == "stance_researcher":
            assert d.actor_id is not None
            if not _visible(view, d.actor_id, ActorProfile):
                return [f"actor profile {d.actor_id} is not in the store at {when}"]
            live = self.registry.live_for_actor(d.actor_id)
            if live is not None:
                return [f"{d.actor_id} is covered by live {live.instance_id}; use rerun"]
            if any(p.role == d.role and p.actor_id == d.actor_id for p in pending):
                return [f"{d.actor_id} is already spawned in this round"]
            return []
        if d.role == "impact_analyst":
            assert d.outcome_id is not None
            errs = []
            if not _visible(view, d.outcome_id, Outcome):
                errs.append(f"outcome {d.outcome_id} is not in the store at {when}")
            errs += [
                f"target {t} is not in the store at {when}"
                for t in d.target_ids
                if not _visible(view, t, ImpactTarget)
            ]
            if errs:
                return errs
            outcome = view.get(d.outcome_id)
            if isinstance(outcome, Outcome):  # 7c v3: only the cells a scoped driver has
                sc = outcome_scope(outcome, scopes(view.query(DriverMarket)))
                outside = [t for t in d.target_ids if sc is not None and t not in sc]
                if outside:
                    return [
                        f"outcome {d.outcome_id} does not apply to {', '.join(outside)} "
                        "(its driver's scope)"
                    ]
            for t in d.target_ids:
                live = self.registry.live_for_cell(d.outcome_id, t)
                if live is not None:
                    return [
                        f"cell ({d.outcome_id}, {t}) is covered by live {live.instance_id}; "
                        "use rerun"
                    ]
                if any(
                    p.role == d.role and p.outcome_id == d.outcome_id and t in p.target_ids
                    for p in pending
                ):
                    return [f"cell ({d.outcome_id}, {t}) is already spawned in this round"]
            return []
        if d.role == "market_attributor":
            assert d.contract_id is not None
            if not view.query(DriverMarket, contract_id=d.contract_id):
                return [f"driver {d.contract_id} is not in the store at {when}"]
            live_a = self.registry.live_for_driver(d.contract_id)
            if live_a is not None:
                return [f"{d.contract_id} is covered by live {live_a.instance_id}; use rerun"]
            if any(p.role == d.role and p.contract_id == d.contract_id for p in pending):
                return [f"an attributor for {d.contract_id} is already spawned in this round"]
            return []
        live = self.registry.live_planner()
        if live is not None:
            return [f"the planner is live as {live.instance_id}; use rerun"]
        if any(p.role == "planner" for p in pending):
            return ["a planner is already spawned in this round"]
        return []

    def _is_attributor(self, d: Spawn | Rerun) -> bool:
        """The attributor's code step costs no LLM call, so it runs on degraded days too (its
        LLM wrapper is then refused by the budget meter)."""
        if isinstance(d, Spawn):
            return d.role == "market_attributor"
        inst = self.registry.get(d.instance_id) if d.instance_id else None
        return inst is not None and inst.role == "market_attributor"

    def _live(self, instance_id: str) -> tuple[RoleInstance | None, list[str]]:
        inst = self.registry.get(instance_id)
        if inst is None:
            return None, [f"unknown instance {instance_id}"]
        if inst.status != "live":
            return inst, [f"{instance_id} is fired"]
        return inst, []

    def _resolve_rerun(
        self, d: Rerun, view: StoreView, as_of: datetime
    ) -> tuple[str | None, list[str], list[str]]:
        if d.instance_id is not None:
            inst, errs = self._live(d.instance_id)
            if inst is not None and inst.role in VERIFIER_ROLES:
                errs = [*errs, f"{inst.instance_id} is run by the verifier panel, not rerun"]
            return d.instance_id, errs, []
        assert d.estimate_id is not None
        est = view.get(d.estimate_id) if d.estimate_id.startswith("est_") else None
        if not isinstance(est, ImpactEstimate):
            return None, [f"estimate {d.estimate_id} is not in the store at {iso(as_of)}"], []
        inst = self.registry.get(est.created_by) if est.created_by else None
        if inst is None or inst.status != "live" or inst.role != "impact_analyst":
            return (
                None,
                [
                    f"no live instance wrote {d.estimate_id}; spawn an impact_analyst for "
                    f"({est.outcome_id}, {est.target_id})"
                ],
                [],
            )
        note = (
            f"Refresh estimate {est.id} (outcome {est.outcome_id}, target {est.target_id}, "
            f"version {est.version})."
        )
        return inst.instance_id, [], [note]

    def _check_state_change(self, d: Directive) -> list[str]:
        if isinstance(d, Broadcast | Escalate | Noop):
            return []
        assert isinstance(d, Fire | Extend | Redirect | GrantTool | RevokeTool)
        inst, errs = self._live(d.instance_id)
        if errs or inst is None:
            return errs
        if isinstance(d, Extend):
            new = (inst.token_cap or 0) + d.tokens
            if new > self._budget.per_day:
                return [
                    f"extend would raise {inst.instance_id}'s per-run token cap to {new}, "
                    f"past the per_day budget {self._budget.per_day}"
                ]
        if isinstance(d, GrantTool) and d.tool in ROLE_NEVER_GRANTABLE.get(inst.role, ()):
            return [
                f"{d.tool} is never grantable to a {inst.role} (it would break the "
                "independence of the double estimate)"
            ]
        if inst.role in VERIFIER_ROLES and not isinstance(d, Fire):
            return [
                f"{inst.instance_id} is run by the verifier panel; "
                "the orchestrator may only fire it"
            ]
        if isinstance(d, GrantTool):
            if d.tool in NEVER_GRANTABLE:
                return [f"{d.tool} is never grantable (a role-exclusive output)"]
            if d.tool not in self._tools.tool_names:
                return [f"unknown tool {d.tool!r}: not in the tool registry"]
            if d.tool in inst.tools:
                return [f"{inst.instance_id} already holds {d.tool}"]
        if isinstance(d, RevokeTool) and d.tool not in inst.tools:
            return [f"{inst.instance_id} does not hold {d.tool}"]
        return []


def _json_native(value: dict[str, Any]) -> dict[str, Any]:
    try:
        out = json.loads(json.dumps(value))
        return out if isinstance(out, dict) else {"raw": repr(value)[:500]}
    except (TypeError, ValueError):
        return {"raw": repr(value)[:500]}


def _compose_notes(inst: RoleInstance, extra: Sequence[str]) -> list[str]:
    """Notes for one run: direction, undelivered broadcasts, this directive's notes, the trail."""
    notes: list[str] = []
    if inst.direction:
        notes.append(f"Direction: {inst.direction}")
    notes += [f"Broadcast: {m}" for m in inst.messages]
    notes += list(extra)
    if inst.runs:
        written = ", ".join(inst.written[-MAX_TRAIL_IDS:]) or "none"
        notes.append(
            f"Your previous run ended '{inst.last_status}': {inst.last_summary or 'no summary'}. "
            f"Objects you wrote: {written}."
        )
    return notes
