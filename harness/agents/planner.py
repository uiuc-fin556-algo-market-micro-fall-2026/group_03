"""The planner role, and the code that applies its plan (phase-2.md §2c).

The planner's plan comes back through ``submit_plan`` (validated, stores nothing). After the
role ends, :func:`apply_plan` stores it:

- one ``ActorProfile`` v1 per chosen actor (``act_<entity_id>``, no stances yet);
- research tasks per actor and joint outcomes, kept in the result (joint outcomes are deferred
  to phase 4 and are not stored as ``Outcome``s);
- in a discovery run, every proposed target as an ``ImpactTarget`` whose
  ``metadata["discovery"]`` says ``pending`` (kept) or ``dropped`` (with the reason). A proposal is
  dropped if its score is below ``min_target_score`` or its ticker has no price data at
  ``as_of``. The run is non-interactive, so the kept list is accepted automatically
  (``accepted_by: "auto"``); in phase 5 the user confirms it.

A plan submitted before the role stopped for another reason (step or budget cap) is still
applied. No plan at all means no actors, and in a discovery run zero proposals.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from harness.agents import prompts
from harness.agents.roles import notes_block
from harness.agents.runner import DEFAULT_KEEP_RECENT_RESULTS, RoleResult, run_role
from harness.agents.setup import SetupResult, build_target, has_prices, scenario_block
from harness.core.models import ActorProfile, ImpactTarget
from harness.core.scenario_config import ScenarioConfig
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.store import ObjectStore
from harness.tools.context import ToolContext
from harness.tools.planning import PlanIn
from harness.tools.registry import Registry

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DiscoveryCounts:
    proposed: int
    accepted: int
    dropped: list[tuple[str, str]]  # (ticker, reason)
    auto_accepted: bool = True  # non-interactive run: the kept list was accepted by code


@dataclass(frozen=True)
class PlanOutcome:
    plan: PlanIn | None
    actor_profiles: list[ActorProfile]
    tasks_by_actor: dict[str, list[str]]  # actor profile id -> questions
    joint_outcomes: list[dict[str, Any]]
    targets: list[ImpactTarget]  # what the analysts study: configured, or kept by discovery
    discovery: DiscoveryCounts | None
    notes: list[str] = field(default_factory=list)
    # Profiles this call created; a re-run (phase 3, user edit) keeps existing ones as they are.
    new_actor_ids: list[str] = field(default_factory=list)


def actor_profile_id(entity_id: str) -> str:
    return f"{ActorProfile.ID_PREFIX}{entity_id}"


def apply_plan(
    plan: PlanIn | None,
    cfg: ScenarioConfig,
    s: SetupResult,
    *,
    data: DataSource,
    store: ObjectStore,
    as_of: datetime,
) -> PlanOutcome:
    notes: list[str] = []
    if plan is None:
        notes.append("the planner submitted no plan: no actors were researched")
        plan_actors, plan_tasks, plan_joint, proposals = [], [], [], []
    else:
        plan_actors, plan_tasks = plan.actors, plan.tasks
        plan_joint, proposals = plan.joint_outcomes, plan.proposed_targets

    profiles: list[ActorProfile] = []
    new_actor_ids: list[str] = []
    for choice in plan_actors:
        entity = data.entities.lookup(choice.entity_id, as_of=as_of)
        if entity is None:  # submit_plan checked this; the data cannot change within a run
            notes.append(f"actor {choice.entity_id}: unknown entity, skipped")
            continue
        existing = store.get(actor_profile_id(entity.entity_id))
        if isinstance(existing, ActorProfile):  # a re-run: keep the profile and its stances
            profiles.append(existing)
            continue
        profile = ActorProfile(
            id=actor_profile_id(entity.entity_id),
            created_at=as_of,
            name=entity.name,
            kind=entity.kind,
        )
        store.put(profile)
        profiles.append(profile)
        new_actor_ids.append(profile.id)
    tasks: dict[str, list[str]] = {p.id: [] for p in profiles}
    for task in plan_tasks:
        tasks.setdefault(actor_profile_id(task.actor_id), []).append(task.question)

    joint = [
        {"components": dict(j.components), "why": j.why, "status": "deferred to phase 4"}
        for j in plan_joint
    ]

    targets = list(s.targets)
    discovery: DiscoveryCounts | None = None
    if s.discovery:
        cut = cfg.research.min_target_score
        kept: list[ImpactTarget] = []
        dropped: list[tuple[str, str]] = []
        for p in proposals:
            info: dict[str, object] = {"score": p.score, "mechanism": p.mechanism}
            reason = None
            if p.score < cut:
                reason = f"score {p.score:g} below min_target_score {cut:g}"
            elif not has_prices(data, p.ticker, as_of):
                reason = "no price data at as_of"
            if reason is None:
                status: dict[str, object] = {"status": "pending", **info, "accepted_by": "auto"}
                target = build_target(data, p.ticker, as_of, extra={"discovery": status})
                kept.append(target)
                log.info("target discovery: kept %s (score %g)", p.ticker, p.score)
            else:
                status = {"status": "dropped", **info, "reason": reason}
                target = build_target(data, p.ticker, as_of, extra={"discovery": status})
                dropped.append((p.ticker, reason))
                log.info("target discovery: dropped %s: %s", p.ticker, reason)
            if store.get(target.id) is None:  # a re-run never rewrites a stored target
                store.put(target)
        targets = kept
        discovery = DiscoveryCounts(proposed=len(proposals), accepted=len(kept), dropped=dropped)

    return PlanOutcome(
        plan=plan,
        actor_profiles=profiles,
        tasks_by_actor=tasks,
        joint_outcomes=joint,
        targets=targets,
        discovery=discovery,
        notes=notes,
        new_actor_ids=new_actor_ids,
    )


def planner_context(s: SetupResult) -> str:
    lines = [
        "Actors and companies in the data can be found with company_lookup (use `query`, and "
        "`kind` to narrow it) and in the news tools.",
    ]
    if s.discovery:
        lines.append(
            "This run has no targets yet: write proposed targets (ticker, mechanism, score)."
        )
    else:
        lines.append("The targets are fixed: leave proposed_targets empty.")
    return "\n".join(lines)


def run_planner(
    cfg: ScenarioConfig,
    s: SetupResult,
    *,
    llm: LLMClient,
    registry: Registry,
    ctx: ToolContext,
    max_role_tokens: int | None = None,
    keep_recent_results: int = DEFAULT_KEEP_RECENT_RESULTS,
    notes: Sequence[str] = (),
) -> tuple[RoleResult, PlanOutcome]:
    context = planner_context(s) + notes_block(notes)
    system = prompts.render("planner", scenario=scenario_block(cfg, s), context=context)
    result = run_role(
        role="planner",
        system=system,
        task="Plan the research pass now. Finish with submit_plan, then declare_done.",
        llm=llm,
        registry=registry,
        ctx=ctx,
        max_steps=ctx.budget.max_steps_per_role,
        max_role_tokens=max_role_tokens,
        keep_recent_results=keep_recent_results,
    )
    submitted = result.last_results.get("submit_plan")
    plan = PlanIn.model_validate_json(json.dumps(submitted["plan"])) if submitted else None
    outcome = apply_plan(plan, cfg, s, data=ctx.data, store=ctx.store.objects, as_of=ctx.as_of)
    return result, outcome
