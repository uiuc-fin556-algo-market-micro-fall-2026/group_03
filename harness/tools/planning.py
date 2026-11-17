"""``submit_plan``: the planner's structured output (phase-2.md §2c).

The tool validates the plan against the scenario and the data visible at ``as_of`` and returns
it; it **stores nothing**. Runtime code (``harness/agents/planner.py``) stores the actor profiles
and the proposed targets after the planner finishes, so the planner holds no write tool.

Shape rules are ``invalid_args``; references that don't resolve are ``rejected`` with a reason
the planner can act on. Whether a proposed target is kept (score cut-off, price data) is decided
by runtime code, so every dropped one can be counted and explained.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from harness.core.models import DriverMarket, NonBlankStr, Scenario, Unit
from harness.store import StoreError
from harness.tools.context import ToolContext
from harness.tools.registry import Tool, ToolInput, ToolOutput, ToolRejected


class ActorChoice(ToolInput):
    entity_id: NonBlankStr = Field(description="Entity id of an actor whose stance matters.")
    why: NonBlankStr


class ResearchTask(ToolInput):
    actor_id: NonBlankStr = Field(description="entity_id of one of the chosen actors.")
    question: NonBlankStr


class JointOutcome(ToolInput):
    components: dict[str, bool] = Field(
        min_length=2, description="Driver contract id -> resolves yes (true) or no (false)."
    )
    why: NonBlankStr


class ProposedTarget(ToolInput):
    ticker: NonBlankStr
    mechanism: NonBlankStr = Field(description="How the outcome would reach this target.")
    score: Unit = Field(description="Initial confidence that an effect exists, 0 to 1.")


class PlanIn(ToolInput):
    actors: list[ActorChoice] = Field(default_factory=list)
    tasks: list[ResearchTask] = Field(default_factory=list)
    joint_outcomes: list[JointOutcome] = Field(
        default_factory=list, description="Combinations worth studying later (not this run)."
    )
    proposed_targets: list[ProposedTarget] = Field(
        default_factory=list, description="Only when the scenario lists no targets."
    )
    notes: str | None = None


class PlanOut(ToolOutput):
    accepted: bool
    plan: dict[str, Any]
    note: str


def _dupes(values: list[str]) -> list[str]:
    return sorted({v for v in values if values.count(v) > 1})


def submit_plan(args: PlanIn, ctx: ToolContext, as_of: datetime) -> PlanOut:
    try:
        scenario = ctx.store.objects.get(ctx.scenario_id)
    except StoreError:
        scenario = None
    if not isinstance(scenario, Scenario):
        raise ToolRejected("rejected", f"scenario {ctx.scenario_id!r} is not set up in this run")

    actor_ids = [a.entity_id for a in args.actors]
    if _dupes(actor_ids):
        raise ToolRejected("rejected", f"actor(s) listed more than once: {_dupes(actor_ids)}")
    unknown = [e for e in actor_ids if ctx.data.entities.lookup(e, as_of=as_of) is None]
    if unknown:
        raise ToolRejected("rejected", f"unknown entity id(s) at {as_of}: {unknown}")
    orphans = sorted({t.actor_id for t in args.tasks} - set(actor_ids))
    if orphans:
        raise ToolRejected("rejected", f"task actor(s) not in actors: {orphans}")

    contracts = set()
    for mid in scenario.driver_market_ids:
        market = ctx.store.objects.get(mid)
        if isinstance(market, DriverMarket):
            contracts.add(market.contract_id)
    for joint in args.joint_outcomes:
        stray = sorted(set(joint.components) - contracts)
        if stray:
            raise ToolRejected(
                "rejected", f"joint outcome names contracts not among the drivers: {stray}"
            )

    if args.proposed_targets and scenario.target_ids:
        raise ToolRejected(
            "rejected", "this scenario has fixed targets; proposed_targets must be empty"
        )
    tickers = [t.ticker for t in args.proposed_targets]
    if _dupes(tickers):
        raise ToolRejected("rejected", f"target(s) proposed more than once: {_dupes(tickers)}")

    return PlanOut(
        accepted=True,
        plan=args.model_dump(mode="json"),
        note="plan recorded; it is applied when you call declare_done (a later plan replaces it)",
    )


TOOLS = [
    Tool(
        "submit_plan",
        "Submit the research plan: actors whose stances matter, research tasks per actor, joint "
        "outcomes worth studying later, and (only when the scenario lists no targets) proposed "
        "targets with mechanism and score. Validated now, applied after you finish.",
        PlanIn,
        PlanOut,
        submit_plan,
    )
]
