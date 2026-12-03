"""Run one role instance for the executor (phase-3.md §3c).

``RoleLauncher.launch`` turns a :class:`RoleInstance` into a call of the phase-2 role functions,
with the instance's own tool set (role permissions plus grants minus revokes), its per-run token
cap, the orchestrator's notes, and a ``ToolContext`` fixed at ``as_of`` (the event's step time,
never later than the clock). The instance id is the ``agent_id``, so its trail (tool calls, LLM
calls, written objects) is stored under it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from harness.agents.planner import run_planner
from harness.agents.roles import run_impact_analyst, run_stance_researcher
from harness.agents.runner import RoleResult
from harness.agents.setup import SetupResult
from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import ActorProfile, ImpactTarget, Outcome
from harness.core.scenario_config import ScenarioConfig
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.runtime.instances import RoleInstance
from harness.store import RunStore
from harness.tools.context import ToolContext
from harness.tools.registry import Registry


class RoleLauncher:
    def __init__(
        self,
        cfg: ScenarioConfig,
        setup: SetupResult | None,
        *,
        data: DataSource,
        store: RunStore,
        llm: LLMClient,
        registry: Registry,
        budget: BudgetMeter,
        run_id: str,
    ) -> None:
        self._cfg = cfg
        self.setup = setup  # may be set later (a replay adopts the setup pass first)
        self._data = data
        self._store = store
        self._llm = llm
        self._registry = registry
        self._budget = budget
        self._run_id = run_id

    def launch(self, inst: RoleInstance, notes: Sequence[str], as_of: datetime) -> dict[str, Any]:
        ctx = ToolContext(
            as_of=as_of,
            run_id=self._run_id,
            scenario_id=self._cfg.scenario.id,
            agent_id=inst.instance_id,
            data=self._data,
            store=self._store,
            budget=self._budget,
            clock=ReplayClock(start=as_of, end=as_of),
            analysis=self._cfg.analysis,
            research=self._cfg.research,
        )
        registry = self._registry.with_permissions(inst.role, inst.tools)
        if self.setup is None:
            raise RuntimeError("the launcher has no setup yet")
        setup = replace(self.setup, as_of=as_of)  # the scenario block shows the event's time
        view = self._store.objects.as_of(as_of)
        common: dict[str, Any] = dict(
            llm=self._llm,
            registry=registry,
            ctx=ctx,
            max_role_tokens=inst.token_cap,
            keep_recent_results=self._cfg.research.keep_recent_results,
            notes=list(notes),
        )
        extra: dict[str, Any] = {}
        if inst.role == "stance_researcher":
            profile = view.get(inst.actor_id or "")
            if not isinstance(profile, ActorProfile):
                raise LookupError(f"actor profile {inst.actor_id} is not visible at {as_of}")
            result = run_stance_researcher(self._cfg, setup, profile, [], **common)
        elif inst.role == "impact_analyst":
            outcome = view.get(inst.outcome_id or "")
            group = [view.get(t) for t in inst.target_ids]
            if not isinstance(outcome, Outcome) or not all(
                isinstance(t, ImpactTarget) for t in group
            ):
                raise LookupError(f"the scope of {inst.instance_id} is not visible at {as_of}")
            targets = [t for t in group if isinstance(t, ImpactTarget)]
            result = run_impact_analyst(self._cfg, setup, outcome, targets, **common)
        elif inst.role == "market_attributor":
            from harness.agents.attributor import run_market_attributor
            from harness.agents.setup import scenario_block

            result = run_market_attributor(
                inst.contract_id or "",
                scenario=scenario_block(self._cfg, setup),
                llm=self._llm,
                registry=registry,
                ctx=ctx,
                max_role_tokens=inst.token_cap,
                keep_recent_results=self._cfg.research.keep_recent_results,
                notes=list(notes),
            )
        elif inst.role == "planner":
            result, plan = run_planner(self._cfg, setup, **common)
            extra["new_actor_ids"] = list(plan.new_actor_ids)
        else:
            raise ValueError(f"role {inst.role!r} cannot be launched")
        return {**run_summary(result), **extra}


def run_summary(result: RoleResult) -> dict[str, Any]:
    """JSON-native summary of one run, stored in the directive's ``result.run``."""
    return {
        "status": result.status,
        "steps": result.steps,
        "tokens_in": result.tokens_in,
        "tokens_out": result.tokens_out,
        "tool_calls": result.tool_calls,
        "summary": result.summary,
        "written": list(result.written),
        "error": result.error,
    }
