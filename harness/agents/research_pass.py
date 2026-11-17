"""One static research pass: setup -> planner -> stance researchers -> impact analysts.

The order is fixed code (no orchestrator until phase 3). Instances of the same role run
concurrently, at most ``max_concurrency`` at once (the caller reads it from
``HARNESS_LLM_MAX_CONCURRENCY``). Every agent gets its own ``ToolContext``; all share one budget
meter and one clock fixed at ``as_of``, so ``ctx.as_of == clock.now()`` and every object
written in the pass is stamped ``as_of``.

After the analysts, every outcome x target cell an analyst left without an estimate (it stopped
early, never started because the budget ran out, or finished without one) is written as a
``pending`` estimate by the runtime (``created_by`` None, ``method`` "runtime", the reason in
``rationale``). 2d builds the aggregator and the report on top of :class:`PassResult`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta

from harness.agents.planner import PlanOutcome, run_planner
from harness.agents.roles import analyst_groups, run_impact_analyst, run_stance_researcher
from harness.agents.runner import RoleResult
from harness.agents.setup import SetupResult, set_up
from harness.core.budget import BudgetMeter, BudgetUsage
from harness.core.clock import Clock, ReplayClock
from harness.core.models import ImpactEstimate, ImpactTarget, Outcome
from harness.core.scenario_config import ScenarioConfig
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.store import RunStore
from harness.tools import default_registry
from harness.tools.context import ToolContext
from harness.tools.knowledge import agent_slug
from harness.tools.registry import Registry

__all__ = ["PassResult", "analyst_groups", "run_research_pass"]


@dataclass(frozen=True)
class PassResult:
    setup: SetupResult
    plan: PlanOutcome
    planner: RoleResult
    researchers: list[RoleResult]
    analysts: list[RoleResult]
    pending: list[str]  # ids of the pending estimates the runtime wrote
    not_started: list[str]  # agent ids that got no LLM call (budget exhausted first)
    budget: BudgetUsage


def _run_all[T](jobs: Sequence[Callable[[], T]], max_concurrency: int) -> list[T]:
    with ThreadPoolExecutor(max_workers=max_concurrency) as pool:
        return list(pool.map(lambda job: job(), jobs))


def run_research_pass(
    cfg: ScenarioConfig,
    *,
    data: DataSource,
    store: RunStore,
    llm: LLMClient,
    run_id: str,
    as_of: datetime,
    max_concurrency: int = 2,
    registry: Registry | None = None,
    budget: BudgetMeter | None = None,
    clock: Clock | None = None,
) -> PassResult:
    """Run the pass. ``budget`` and ``clock`` may be shared with later steps of the run."""
    if max_concurrency < 1:
        raise ValueError("max_concurrency must be at least 1")
    as_of = ensure_utc(as_of)
    registry = registry or default_registry()
    clock = clock or ReplayClock(start=as_of, end=as_of)  # fixed: a static pass has one moment
    if clock.now() != as_of:
        raise ValueError("the clock must stand at as_of (ctx.as_of == clock.now())")
    budget = budget or BudgetMeter(cfg.scenario.budget)

    def ctx(agent_id: str) -> ToolContext:
        return ToolContext(
            as_of=as_of,
            run_id=run_id,
            scenario_id=cfg.scenario.id,
            agent_id=agent_id,
            data=data,
            store=store,
            budget=budget,
            clock=clock,
        )

    s = set_up(cfg, data=data, store=store.objects, as_of=as_of)
    planner, plan = run_planner(cfg, s, llm=llm, registry=registry, ctx=ctx("planner#1"))

    research_jobs = [
        (
            lambda p=p, i=i: run_stance_researcher(
                cfg,
                s,
                p,
                plan.tasks_by_actor.get(p.id, []),
                llm=llm,
                registry=registry,
                ctx=ctx(f"stance_researcher#{i}"),
            )
        )
        for i, p in enumerate(plan.actor_profiles, start=1)
    ]
    researchers = _run_all(research_jobs, max_concurrency)

    cells: list[tuple[str, Outcome, list[ImpactTarget]]] = []
    for outcome in s.outcomes:
        for group in analyst_groups(plan.targets, cfg.research.analyst_group_size):
            cells.append((f"impact_analyst#{len(cells) + 1}", outcome, group))
    analyst_jobs = [
        (
            lambda a=a, o=o, g=g: run_impact_analyst(
                cfg, s, o, g, llm=llm, registry=registry, ctx=ctx(a)
            )
        )
        for a, o, g in cells
    ]
    analysts = _run_all(analyst_jobs, max_concurrency)

    pending: list[str] = []
    for (agent_id, outcome, group), result in zip(cells, analysts, strict=True):
        for target in group:
            found = store.objects.query(
                ImpactEstimate, created_by=agent_id, outcome_id=outcome.id, target_id=target.id
            )
            if found:
                continue
            why = (
                f"{agent_id} finished without an estimate"
                if result.status == "done"
                else f"{agent_id} stopped with status {result.status}"
            )
            est = ImpactEstimate(
                id=f"est_{agent_slug(agent_id)}_{outcome.id}_{target.id}",
                created_at=as_of,
                outcome_id=outcome.id,
                target_id=target.id,
                status="pending",
                horizon=timedelta(days=cfg.research.horizon_days),
                method="runtime",
                rationale=f"not estimated: {why}",
            )
            store.objects.put(est)
            pending.append(est.id)

    everyone = [planner, *researchers, *analysts]
    not_started = [r.agent_id for r in everyone if r.steps == 0 and r.status == "budget_exhausted"]
    return PassResult(
        setup=s,
        plan=plan,
        planner=planner,
        researchers=researchers,
        analysts=analysts,
        pending=pending,
        not_started=not_started,
        budget=budget.usage(),
    )
