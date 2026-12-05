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
from typing import Literal

from harness.agents.planner import PlanOutcome, run_planner
from harness.agents.roles import (
    analyst_cells,
    analyst_groups,
    assign_documents,
    run_impact_analyst,
    run_stance_researcher,
)
from harness.agents.runner import RoleResult
from harness.agents.setup import SetupResult, set_up
from harness.core.budget import BudgetMeter, BudgetUsage
from harness.core.clock import Clock, ReplayClock
from harness.core.models import ActorProfile, ImpactEstimate, ImpactTarget, Outcome
from harness.core.scenario_config import ResearchSettings, ScenarioConfig
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource, Document
from harness.llm.client import LLMClient
from harness.store import RunStore
from harness.tools import default_registry
from harness.tools.context import ToolContext
from harness.tools.knowledge import agent_slug
from harness.tools.registry import Registry

__all__ = ["PassResult", "analyst_groups", "role_token_cap", "run_research_pass"]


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


COVERAGE_DOC_LIMIT = 100_000  # 7c v2.1: every document before as_of (an empty query matches all)

RoleKind = Literal["planner", "stance_researcher", "impact_analyst", "reporter", "verifier"]


def role_token_cap(
    research: ResearchSettings, max_tokens_per_run: int, kind: RoleKind, n: int
) -> int:
    """Token cap of one instance: its kind's share of the run budget, split over ``n`` instances."""
    share: float = getattr(research.role_token_shares, kind)
    return int(share * max_tokens_per_run / max(n, 1))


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
    registry = registry or default_registry(
        exposure_reasoning=cfg.research.exposure_reasoning,
        market_reads=bool(cfg.evidence_contracts),
    )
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
            analysis=cfg.analysis,
            research=cfg.research,
        )

    s = set_up(cfg, data=data, store=store.objects, as_of=as_of)
    total = cfg.scenario.budget.max_tokens_per_run
    keep = cfg.research.keep_recent_results

    def cap(kind: RoleKind, n: int) -> int:
        return role_token_cap(cfg.research, total, kind, n)

    planner, plan = run_planner(
        cfg,
        s,
        llm=llm,
        registry=registry,
        ctx=ctx("planner#1"),
        max_role_tokens=cap("planner", 1),
        keep_recent_results=keep,
    )

    researcher_cap = cap("stance_researcher", len(plan.actor_profiles))
    assigned: dict[str, list[Document]] = {}
    if cfg.research.stance_doc_coverage:  # 7c v2.1: every document before as_of, to one each
        docs = data.text.search("", as_of=as_of, limit=COVERAGE_DOC_LIMIT)
        assigned = assign_documents(docs, plan.actor_profiles)

    def researcher(i: int, profile: ActorProfile) -> Callable[[], RoleResult]:
        return lambda: run_stance_researcher(
            cfg,
            s,
            profile,
            plan.tasks_by_actor.get(profile.id, []),
            llm=llm,
            registry=registry,
            ctx=ctx(f"stance_researcher#{i}"),
            max_role_tokens=researcher_cap,
            keep_recent_results=keep,
            assigned=assigned.get(profile.id, []),
        )

    researchers = _run_all(
        [researcher(i, p) for i, p in enumerate(plan.actor_profiles, start=1)], max_concurrency
    )

    cells: list[tuple[str, Outcome, list[ImpactTarget]]] = [
        (f"impact_analyst#{i}", outcome, group)
        for i, (outcome, group) in enumerate(
            analyst_cells(
                s.outcomes, plan.targets, s.driver_markets, cfg.research.analyst_group_size
            ),
            start=1,
        )
    ]
    analyst_cap = cap("impact_analyst", len(cells))

    def analyst(
        agent_id: str, outcome: Outcome, group: list[ImpactTarget]
    ) -> Callable[[], RoleResult]:
        return lambda: run_impact_analyst(
            cfg,
            s,
            outcome,
            group,
            llm=llm,
            registry=registry,
            ctx=ctx(agent_id),
            max_role_tokens=analyst_cap,
            keep_recent_results=keep,
        )

    analysts = _run_all([analyst(a, o, g) for a, o, g in cells], max_concurrency)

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
