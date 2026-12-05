"""One static run (phase-2.md §2d): research pass -> probabilities -> aggregate -> reporter ->
render -> report check. Writes ``report.md``, ``report.json`` and the ``runs`` row.

Everything shares one budget meter and one clock fixed at ``as_of``. A failed report check
does not hide the report: both files are written, ``report.json`` lists the problems, and the
caller (``scripts/run_static.py``) exits non-zero.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.agents.probabilities import (
    DriverProbability,
    bayes_inputs,
    driver_probabilities,
)
from harness.agents.report import (
    DiscoverySummary,
    ReportData,
    build_report_data,
    render_markdown,
)
from harness.agents.report_check import CheckResult, check_report
from harness.agents.reporter import footnote_ids, run_reporter
from harness.agents.research_pass import PassResult, role_token_cap, run_research_pass
from harness.agents.roles import run_impact_analyst
from harness.agents.runner import RoleResult
from harness.agents.setup import scenario_block
from harness.core.budget import BudgetMeter, BudgetUsage
from harness.core.clock import ReplayClock
from harness.core.models import Claim, Event, ImpactEstimate, ImpactTarget, Outcome
from harness.core.scenario_config import ScenarioConfig
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.quant.aggregate import AggregateResult, Driver, Held, aggregate
from harness.store import RunRecord, RunStore
from harness.tools import default_registry
from harness.tools.context import ToolContext
from harness.tools.reporting import submit_report_tool
from harness.verify.accepted import accepted_evidence, verified_inputs
from harness.verify.panel import SETUP_EVENT_ID, RerunOutcome, VerifierPanel
from harness.verify.summary import verification_summary

log = logging.getLogger(__name__)

ASSUMPTION_NOTES = (
    "Assumption (open question 16.1): driver probabilities are the mid of the venue of record.",
    "Assumption (open question 16.5): driver effects add and are independent; correlated "
    "drivers make the interval too narrow until joint outcomes are modelled (phase 4).",
)
BAYESIAN_NOTES = (
    "Assumption (open question 16.1): driver probabilities are the mid of the venue of record; "
    "the band around it comes from its spread and the gap to other venues.",
    "Assumption (open question 16.5): driver effects add; the drivers' outcomes are joined by a "
    "Gaussian copula on the correlation of their logit changes.",
    "Research estimates are the prior; only market evidence that passed the attributor's tests "
    "is combined with them. Intervals are central Monte Carlo intervals.",
)


@dataclass(frozen=True)
class StaticRunResult:
    run_id: str
    scenario_id: str
    run_dir: Path
    report_md: Path
    report_json: Path
    check: CheckResult
    budget: BudgetUsage
    pass_result: PassResult
    reporter: RoleResult | None


def _notes(
    pr: PassResult,
    probabilities: Mapping[str, DriverProbability],
    usage: BudgetUsage,
    reporter: RoleResult,
    prose: Mapping[str, str] | None,
    aggregation: str = "simple",
) -> list[str]:
    notes: list[str] = []
    if usage.reason:
        notes.append(f"Budget exhausted ({usage.reason}); unfinished items are marked pending.")
    if pr.pending:
        notes.append(
            f"{len(pr.pending)} outcome × target cells are pending (not estimated before the "
            "roles stopped)."
        )
    if pr.not_started:
        notes.append(f"{len(pr.not_started)} roles did not start: {', '.join(pr.not_started)}.")
    for r in [pr.planner, *pr.researchers, *pr.analysts, reporter]:
        if r.status != "done" and r.agent_id not in pr.not_started:
            notes.append(
                f"{r.agent_id} stopped with status {r.status}"
                + (f": {r.error}" if r.error else ".")
            )
    notes += pr.setup.notes + pr.plan.notes
    for p in probabilities.values():
        if p.p is None:
            notes.append(
                f"No probability for {p.contract_id}: {p.note}; its forecasts are pending."
            )
    if pr.plan.joint_outcomes:
        notes.append(
            f"{len(pr.plan.joint_outcomes)} joint outcome(s) were listed by the planner and "
            "deferred to phase 4."
        )
    if prose is None:
        notes.append("The reporter submitted no prose.")
    return [*notes, *(BAYESIAN_NOTES if aggregation == "bayesian" else ASSUMPTION_NOTES)]


def verification_notes(summary: Mapping[str, Any]) -> list[str]:
    """Report notes on the verifier panel (phase 4d). Held-back estimates are named as such."""
    if not summary:
        return []
    est = summary.get("estimates", {})
    notes = [
        "Verifier panel: "
        + ", ".join(f"{n} estimate(s) {k.replace('_', ' ')}" for k, n in sorted(est.items()))
        + ". Only accepted estimates reach the forecast."
    ]
    if summary.get("awaiting_review"):
        notes.append(
            f"{summary['awaiting_review']} estimate(s) are awaiting review: the LLM budget ran out "
            "before they could be verified, so they are left out of the forecast (not pending: "
            "the research exists but is unverified)."
        )
    if summary.get("escalated"):
        notes.append(f"{summary['escalated']} estimate(s) were escalated for human review.")
    return notes


def _verify(
    cfg: ScenarioConfig,
    pr: PassResult,
    *,
    data: DataSource,
    store: RunStore,
    llm: LLMClient,
    budget: BudgetMeter,
    run_id: str,
    at: datetime,
) -> None:
    """Run the verifier panel on the research pass; a revision reruns the proposing analyst."""
    registry = default_registry(
        exposure_reasoning=cfg.research.exposure_reasoning,
        market_reads=bool(cfg.evidence_contracts),
    )
    n_analysts = max(len(pr.analysts), 1)

    def rerun(
        est: ImpactEstimate, notes: list[str], when: datetime, event: Event, n: int
    ) -> RerunOutcome:
        view = store.objects.as_of(when)
        outcome, target = view.get(est.outcome_id), view.get(est.target_id)
        if not isinstance(outcome, Outcome) or not isinstance(target, ImpactTarget):
            return RerunOutcome("rejected", 0, "the cell is not visible")
        ctx = ToolContext(
            as_of=when,
            run_id=run_id,
            scenario_id=cfg.scenario.id,
            agent_id=est.created_by or "impact_analyst#0",
            data=data,
            store=store,
            budget=budget,
            clock=ReplayClock(start=when, end=when),
            analysis=cfg.analysis,
            research=cfg.research,
        )
        r = run_impact_analyst(
            cfg,
            pr.setup,
            outcome,
            [target],
            llm=llm,
            registry=registry,
            ctx=ctx,
            max_role_tokens=role_token_cap(
                cfg.research, cfg.scenario.budget.max_tokens_per_run, "impact_analyst", n_analysts
            ),
            keep_recent_results=cfg.research.keep_recent_results,
            notes=notes,
        )
        return RerunOutcome(r.status, r.steps)

    panel = VerifierPanel(
        cfg,
        setup=lambda: pr.setup,
        data=data,
        store=store,
        llm=llm,
        budget=budget,
        registry=registry,
        run_id=run_id,
        rerun=rerun,
    )
    panel.review(at, Event(id=SETUP_EVENT_ID, created_at=at, kind="heartbeat", occurred_at=at))


def _discovery(pr: PassResult, agg: AggregateResult) -> DiscoverySummary | None:
    d = pr.plan.discovery
    if d is None:
        return None
    kept = {t.id for t in pr.plan.targets}
    effect = sum(1 for f in agg.forecasts if f.target_id in kept and f.status == "estimated")
    return DiscoverySummary(
        proposed=d.proposed,
        kept=d.accepted,
        dropped=list(d.dropped),
        with_effect=effect,
        auto_accepted=d.auto_accepted,
    )


def run_static(
    cfg: ScenarioConfig,
    *,
    data: DataSource,
    run_dir: Path,
    run_id: str,
    llm: LLMClient,
    as_of: datetime,
    max_concurrency: int,
    git_commit: str | None,
    config_hash: str,
    overrides: Mapping[str, Any] | None = None,
) -> StaticRunResult:
    as_of = ensure_utc(as_of)
    scenario_id = cfg.scenario.id
    clock = ReplayClock(start=as_of, end=as_of)
    budget = BudgetMeter(cfg.scenario.budget)
    run_dir.mkdir(parents=True, exist_ok=True)
    store = RunStore.open(run_dir / "store.sqlite", scenario_id=scenario_id)
    try:
        store.logs.record_run(
            RunRecord(
                run_id=run_id,
                scenario_id=scenario_id,
                dataset_manifest=data.manifest.model_dump(mode="json"),
                git_commit=git_commit,
                config_hash=config_hash,
                created_at=as_of,
            )
        )
        pr = run_research_pass(
            cfg,
            data=data,
            store=store,
            llm=llm,
            run_id=run_id,
            as_of=as_of,
            max_concurrency=max_concurrency,
            budget=budget,
            clock=clock,
        )

        verification: dict[str, Any] = {}
        if cfg.verify.enabled:  # phase 4d: verify before anything reaches the forecast
            _verify(
                cfg, pr, data=data, store=store, llm=llm, budget=budget, run_id=run_id, at=as_of
            )
            verification = verification_summary(store.objects.as_of(as_of))
        probabilities = driver_probabilities(data, pr.setup.driver_markets, as_of)
        view = store.objects.as_of(as_of)
        drivers = [
            Driver(m.contract_id, f"out_{m.contract_id}_yes", f"out_{m.contract_id}_no")
            for m in pr.setup.driver_markets
        ]
        probs = {k: v.p for k, v in probabilities.items()}
        estimates = view.query(ImpactEstimate)
        held: list[Held] = []
        if cfg.verify.enabled:
            estimates, held = verified_inputs(view, estimates)
        bayes = None
        if cfg.analysis.aggregation == "bayesian":
            bayes, _ = bayes_inputs(data, view, pr.setup.driver_markets, as_of, probs, cfg.analysis)
            if cfg.verify.enabled:
                bayes = replace(
                    bayes, market_evidence=accepted_evidence(view, bayes.market_evidence)
                )
        agg = aggregate(
            scenario_id=scenario_id,
            as_of=as_of,
            targets=pr.plan.targets,
            drivers=drivers,
            probabilities=probs,
            estimates=estimates,
            claims={c.id: c for c in view.query(Claim)},
            aggregation=cfg.analysis.aggregation,
            bayes=bayes,
            held=held,
        )
        for f in agg.forecasts:
            store.objects.put(f)
        discovery = _discovery(pr, agg)

        draft = build_report_data(
            store.objects.as_of(as_of),
            run_id=run_id,
            scenario_id=scenario_id,
            as_of=as_of,
            probabilities=probabilities,
            cells=agg.cells,
            discovery=discovery,
        )
        ids = footnote_ids(draft)
        registry = default_registry(replace=[submit_report_tool(ids)])
        ctx = ToolContext(
            as_of=as_of,
            run_id=run_id,
            scenario_id=scenario_id,
            agent_id="reporter#1",
            data=data,
            store=store,
            budget=budget,
            clock=clock,
        )
        reporter, prose = run_reporter(
            render_markdown(draft),
            ids,
            llm=llm,
            registry=registry,
            ctx=ctx,
            scenario=scenario_block(cfg, pr.setup),
            max_role_tokens=role_token_cap(
                cfg.research, cfg.scenario.budget.max_tokens_per_run, "reporter", 1
            ),
            keep_recent_results=cfg.research.keep_recent_results,
        )

        usage = budget.usage()
        statuses = [
            {"agent_id": r.agent_id, "status": r.status, "steps": r.steps}
            for r in [pr.planner, *pr.researchers, *pr.analysts, reporter]
        ]
        data_final: ReportData = draft.model_copy(
            update={
                "prose": dict(prose or {}),
                "notes": _notes(pr, probabilities, usage, reporter, prose, cfg.analysis.aggregation)
                + verification_notes(verification),
                "run_info": {
                    "verification": verification,
                    "budget": {
                        "llm_calls": usage.llm_calls,
                        "tokens_in": usage.tokens_in,
                        "tokens_out": usage.tokens_out,
                        "tokens_unreported": usage.tokens_unreported,
                        "exhausted": usage.reason,
                    },
                    "overrides": dict(overrides or {}),
                    "max_concurrency": max_concurrency,
                    "git_commit": git_commit,
                    "config_hash": config_hash,
                    "roles": statuses,
                },
            }
        )
        md = render_markdown(data_final)
        check = check_report(md, store.objects)
        data_final = data_final.model_copy(
            update={"check": {"ok": check.ok, "problems": list(check.problems)}}
        )
        report_md = run_dir / "report.md"
        report_json = run_dir / "report.json"
        report_md.write_text(md, encoding="utf-8")
        report_json.write_text(data_final.model_dump_json(indent=2), encoding="utf-8")
        if not check.ok:
            log.error("report check failed: %s", check.problems)
        return StaticRunResult(
            run_id=run_id,
            scenario_id=scenario_id,
            run_dir=run_dir,
            report_md=report_md,
            report_json=report_json,
            check=check,
            budget=usage,
            pass_result=pr,
            reporter=reporter,
        )
    finally:
        store.close()
