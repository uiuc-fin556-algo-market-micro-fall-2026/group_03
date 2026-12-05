"""Replay runner (phase-3.md §3e): walk the replay clock through a dataset and run the loop.

**Start.** ``set_up`` plus the phase-2 research pass at ``start`` (approved Q1), charged to the
first simulated day; its instances are adopted by the executor, so later events rerun them; then
every target gets its first forecast version.

**Steps.** For each clock step ``(prev, now]``: collect the events of every source (all read at
``as_of = now``), publish them on the bus and drain it. The bus handler counts the event against
the per-event budget, orchestrates, re-weights and writes the changelog. Every tool call in an
event runs at ``as_of = event time = now``.

**Days.** A simulated day is a UTC date. When a step reaches or passes midnight, the day ends: its
``replay_days`` row is written, the store is copied to ``checkpoints/<date>.sqlite`` (the two most
recent are kept, plus ``final.sqlite`` at the end) and the day budget resets. When the day's LLM
budget runs out, the rest of that day runs with the rule orchestrator, no LLM roles and a
code-written changelog (logged, and recorded in ``replay_days.degraded_at``). When a run cap runs
out, every remaining day runs that way (a new day brings no run budget back).

**Resume.** ``resume=True`` restores the latest checkpoint over ``store.sqlite`` (dropping anything
written after it) and continues from its clock time. The router, the executor's role registry and
the forecasts rebuild from the store, and the budget meter from ``llm_calls``, so with FakeLLM or
the rule orchestrator a resumed run ends in the same store as an uninterrupted one.
See docs/decisions.md "Replay runner, budgets and checkpoints".
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, Protocol

from harness.agents.research_pass import run_research_pass
from harness.agents.roles import analyst_cells
from harness.agents.setup import (
    SetupResult,
    at_time,
    evidence_contracts,
    scenario_block,
    set_up,
)
from harness.core.clock import ReplayClock
from harness.core.models import (
    DriverMarket,
    Event,
    ImpactTarget,
    Outcome,
    Scenario,
)
from harness.core.scenario_config import ScenarioConfig
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.runtime.budget import LayeredBudgetMeter
from harness.runtime.bus import EventBus
from harness.runtime.detector import MarketMoveDetector
from harness.runtime.directives import SETUP_EVENT_ID, DirectiveExecutor, Rerun, Spawn
from harness.runtime.forecasting import (
    Changelog,
    ChangelogReporter,
    Forecaster,
    ForecastingHandler,
)
from harness.runtime.launch import RoleLauncher, run_summary
from harness.runtime.operator import OperatorApplier, budget_in_force
from harness.runtime.orchestrator import (
    LLMOrchestrator,
    OrchestratedHandler,
    Orchestrator,
    RuleOrchestrator,
)
from harness.runtime.router import RoutedEvent, Router
from harness.runtime.sources import (
    DriverRef,
    EventSource,
    HeartbeatSource,
    NewSourceSource,
    ResolutionSource,
    UserEditSource,
    collect_events,
    iso,
)
from harness.store import ReplayDayRecord, RunRecord, RunStore
from harness.store.digest import store_digest
from harness.tools import default_registry
from harness.verify.panel import RerunOutcome, VerifierPanel
from harness.verify.summary import verification_summary

log = logging.getLogger(__name__)

KEEP_CHECKPOINTS = 2
DEGRADED_REASON = "the LLM budget for the day is used up"
RUN_DEGRADED_REASON = "the LLM budget for the run is used up"
OrchestratorKind = Literal["rule", "llm"]


class ReplayError(RuntimeError):
    """A replay that cannot start or resume (bad settings, no checkpoint, mismatch)."""


class ReplayStopped(RuntimeError):
    """The step control asked the replay to stop (phase 5b: an operator's stop). Final."""


class StepControl(Protocol):
    """Hook between clock steps (phase-5.md §5b): pacing, pause, single step, stop.

    ``before_step(prev, now)`` runs before the events of ``(prev, now]`` are collected; it may wait
    (pause, pacing) and returns False to stop the replay (:class:`ReplayStopped`). ``after_step``
    runs once the step is handled. A control must never write to the run store, so a run that was
    paused and resumed ends in the same store as one that was not.

    Phase 5e: a control may also have ``bind_operator(applier)``; the runner then hands it an
    :class:`~harness.runtime.operator.OperatorApplier`, through which operator actions (budget,
    redirect, flags) are applied. Those do change the run: each is recorded as a ``user_edit``
    event at the replay clock it was applied at.
    """

    async def before_step(self, prev: datetime, now: datetime) -> bool: ...

    def after_step(self, now: datetime) -> None: ...


class ReplayBudgetReached(RuntimeError):
    """A run or day cap was reached and ``stop_on_budget`` is set (7c): the replay stops instead
    of going on with the rule orchestrator and no LLM roles. ``resumable`` says whether a day
    checkpoint exists; a resume (with the cap raised) restarts from it, redoing the partial day."""

    def __init__(self, reason: str, at: datetime, *, resumable: bool) -> None:
        self.reason, self.at, self.resumable = reason, at, resumable
        where = "resume from the last day checkpoint" if resumable else "no day checkpoint yet"
        super().__init__(f"{reason} reached at {iso(at)}; stopped ({where})")


class ReplayInterrupted(RuntimeError):
    """Raised by the ``stop_after`` test hook to simulate a crash mid-run."""


@dataclass(frozen=True)
class ReplaySettings:
    start: datetime
    end: datetime
    step: timedelta = timedelta(hours=1)
    orchestrator: OrchestratorKind = "rule"
    edits: Path | None = None
    max_concurrency: int = 1
    initial_pass: bool = True
    # 7c: stop at a run or day cap instead of degrading to rules. Not part of ``key()``: it
    # changes nothing while the caps hold, and a resume may set it either way.
    stop_on_budget: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "start", ensure_utc(self.start))
        object.__setattr__(self, "end", ensure_utc(self.end))
        if self.end <= self.start:
            raise ReplayError("end must be after start")
        if self.step <= timedelta(0):
            raise ReplayError("step must be positive")
        if self.max_concurrency < 1:
            raise ReplayError("max_concurrency must be at least 1")

    def key(self) -> dict[str, Any]:
        """What a resume must match."""
        return {
            "start": iso(self.start),
            "end": iso(self.end),
            "step_seconds": int(self.step.total_seconds()),
            "orchestrator": self.orchestrator,
        }


@dataclass(frozen=True)
class ReplayResult:
    run_id: str
    run_dir: Path
    digest: str
    days: list[ReplayDayRecord]
    degraded_days: list[str]
    llm_calls: int
    tokens: int
    manifest: dict[str, Any] = field(default_factory=dict)
    verification: dict[str, Any] = field(default_factory=dict)  # phase 4d run summary


@dataclass
class _Day:
    day: date
    seen: int = 0
    handled: int = 0
    calls_at_start: int = 0
    tokens_at_start: int = 0
    degraded_at: datetime | None = None


def _file_hash(path: Path | None) -> str | None:
    return sha256(path.read_bytes()).hexdigest() if path is not None else None


def load_setup(cfg: ScenarioConfig, store: RunStore, data: DataSource, at: datetime) -> SetupResult:
    """The setup of a run, read back from its store (no writes), for a resumed replay."""
    view = store.objects.as_of(at)
    scenario = view.get(cfg.scenario.id)
    if not isinstance(scenario, Scenario):
        raise ReplayError(f"scenario {cfg.scenario.id} is not in the store")
    markets = sorted(
        view.query(DriverMarket), key=lambda m: cfg.driver_contract_ids.index(m.contract_id)
    )
    infos = {(c.contract_id, c.venue): c for c in data.markets.list_contracts(as_of=at)}
    contracts = {m.contract_id: infos[(m.contract_id, m.venue)] for m in markets}
    outcomes = [o for o in view.query(Outcome) if len(o.components) == 1]
    order = {o: i for i, o in enumerate(o.id for o in outcomes)}
    targets = [
        t
        for t in view.query(ImpactTarget)
        if t.metadata.get("discovery", {}).get("status") != "dropped"
    ]
    return SetupResult(
        scenario=scenario,
        as_of=at,
        driver_markets=markets,
        contracts=contracts,
        outcomes=sorted(outcomes, key=lambda o: order[o.id]),
        targets=targets,
        evidence=evidence_contracts(cfg, list(infos.values())),
    )


class ReplayRunner:
    def __init__(
        self,
        cfg: ScenarioConfig,
        *,
        data: DataSource,
        llm: LLMClient,
        run_dir: Path,
        run_id: str,
        settings: ReplaySettings,
        git_commit: str | None = None,
        config_hash: str | None = None,
        stop_after: datetime | None = None,
        dataset_path: Path | None = None,
        control: StepControl | None = None,
    ) -> None:
        self.cfg = cfg
        self.data = data
        # the dataset folder the run reads (recorded for the scorer; phase 4e)
        self.dataset_path = dataset_path or cfg.dataset
        self.llm = llm
        self.run_dir = run_dir
        self.run_id = run_id
        self.settings = settings
        self.git_commit = git_commit
        self.config_hash = config_hash or cfg.config_hash
        self.stop_after = stop_after
        self.control = control

    # ================================================================== public

    def run(self, *, resume: bool = False) -> ReplayResult:
        return asyncio.run(self._run(resume))

    # ================================================================== setup

    @property
    def _store_path(self) -> Path:
        return self.run_dir / "store.sqlite"

    @property
    def _manifest_path(self) -> Path:
        return self.run_dir / "run_manifest.json"

    def _manifest(self) -> dict[str, Any]:
        if self._manifest_path.exists():
            data: dict[str, Any] = json.loads(self._manifest_path.read_text(encoding="utf-8"))
            return data
        s = self.settings
        return {
            "run_id": self.run_id,
            "kind": "replay",
            "scenario_id": self.cfg.scenario.id,
            "scenario_path": str(self.cfg.source_path),
            "config_hash": self.config_hash,
            "dataset_manifest": self.data.manifest.model_dump(mode="json"),
            "dataset_path": str(self.dataset_path),
            "git_commit": self.git_commit,
            **s.key(),
            "budget": self.cfg.scenario.budget.model_dump(mode="json"),
            "trigger_rules": self.cfg.scenario.trigger_rules.model_dump(mode="json"),
            "edits": str(s.edits) if s.edits else None,
            "edits_sha256": _file_hash(s.edits),
            "max_concurrency": s.max_concurrency,
            "initial_pass": s.initial_pass,
            "resumes": [],
            "degraded_days": [],
            "days": 0,
            "finished": False,
            "digest": None,
        }

    def _write_manifest(self, manifest: dict[str, Any]) -> None:
        self._manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    def _restore(self) -> None:
        try:
            latest = latest_day_checkpoint(self.run_dir)
        except ReplayError:
            raise ReplayError(
                f"no checkpoint to resume from in {self.run_dir / 'checkpoints'}"
            ) from None
        src, dst = sqlite3.connect(latest), sqlite3.connect(self._store_path)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        log.info("resuming %s from checkpoint %s", self.run_id, latest.name)

    def _checkpoint(self, store: RunStore, name: str) -> Path:
        folder = self.run_dir / "checkpoints"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.sqlite"
        dst = sqlite3.connect(path)
        try:
            with store.db._lock:
                store.db.connection.backup(dst)
        finally:
            dst.close()
        days = sorted(p for p in folder.glob("*.sqlite") if p.stem != "final")
        for old in days[:-KEEP_CHECKPOINTS]:
            old.unlink()
        return path

    # ================================================================== the loop

    async def _run(self, resume: bool) -> ReplayResult:
        s, cfg = self.settings, self.cfg
        self.run_dir.mkdir(parents=True, exist_ok=True)
        manifest = self._manifest()
        if resume:
            if not self._manifest_path.exists():
                raise ReplayError(f"{self.run_dir}: no run_manifest.json to resume")
            mismatch = {k: v for k, v in s.key().items() if manifest.get(k) != v}
            if mismatch:
                raise ReplayError(f"resume settings differ from the run's manifest: {mismatch}")
            if manifest.get("dataset_manifest") != self.data.manifest.model_dump(mode="json"):
                raise ReplayError("the dataset differs from the one the run was started on")
            fork = manifest.get("forked_from")
            if fork is not None and "parent_config_hash" not in fork:
                # 7c v2.1: the first start of a fork records its own config and commit (a fork
                # may run a later scenario file); the parent's stay in ``forked_from``
                fork["parent_config_hash"] = manifest.get("config_hash")
                fork["parent_scenario_path"] = manifest.get("scenario_path")
                fork["parent_git_commit"] = manifest.get("git_commit")
                manifest["config_hash"] = self.config_hash
                manifest["scenario_path"] = str(self.cfg.source_path)
                manifest["git_commit"] = self.git_commit
            self._restore()
        elif self._store_path.exists():
            raise ReplayError(f"{self._store_path} exists; use resume or a new run id")
        store = RunStore.open(self._store_path, scenario_id=cfg.scenario.id)
        try:
            return await self._loop(store, manifest, resume)
        finally:
            store.close()

    async def _loop(self, store: RunStore, manifest: dict[str, Any], resume: bool) -> ReplayResult:
        s, cfg = self.settings, self.cfg
        budget = cfg.scenario.budget
        registry = default_registry(
            exposure_reasoning=cfg.research.exposure_reasoning,
            market_reads=bool(cfg.evidence_contracts),
        )
        if resume:
            rows = store.logs.replay_days(run_id=self.run_id)
            if not rows:
                raise ReplayError("the checkpoint has no replay_days row")
            now = rows[-1].clock_time
            meter = LayeredBudgetMeter.rebuilt(
                budget, store.logs.llm_calls(run_id=self.run_id), day=now.date()
            )
            # operator budget changes recorded before the checkpoint stay in force (phase 5e)
            meter.set_budget(budget_in_force(budget, store.objects.as_of(now)))
            setup = load_setup(cfg, store, self.data, s.start)
            manifest["resumes"].append(iso(now))
        else:
            now = s.start
            meter = LayeredBudgetMeter(budget)
            meter.start_day(now.date())
            store.logs.record_run(
                RunRecord(
                    run_id=self.run_id,
                    scenario_id=cfg.scenario.id,
                    dataset_manifest=self.data.manifest.model_dump(mode="json"),
                    git_commit=self.git_commit,
                    config_hash=self.config_hash,
                    created_at=s.start,
                )
            )
        self._write_manifest(manifest)

        launcher = RoleLauncher(
            cfg,
            setup if resume else None,
            data=self.data,
            store=store,
            llm=self.llm,
            registry=registry,
            budget=meter,
            run_id=self.run_id,
        )
        executor = DirectiveExecutor(
            store,
            run_id=self.run_id,
            launcher=launcher,
            registry=registry,
            budget=budget,
            max_concurrency=s.max_concurrency,
        )
        panel = self._panel(store, meter, registry, launcher, executor)
        if not resume:
            setup = self._start(store, meter, executor, panel, launcher)
            launcher.setup = setup

        def scenario_at(t: datetime) -> str:
            return scenario_block(cfg, at_time(cfg, setup, self.data, t))

        rule = RuleOrchestrator(store)
        orch: Orchestrator = rule
        if s.orchestrator == "llm":
            orch = LLMOrchestrator(
                llm=self.llm,
                store=store,
                run_id=self.run_id,
                budget=meter,
                rule=rule,
                scenario=scenario_at,
            )
        forecaster = Forecaster(
            store,
            self.data,
            scenario_id=cfg.scenario.id,
            rules=cfg.scenario.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        if resume:
            self._reaggregate_fork(store, manifest, forecaster, setup, now)
        reporter = ChangelogReporter(
            store=store,
            data=self.data,
            llm=self.llm,
            budget=meter,
            run_id=self.run_id,
            scenario_id=cfg.scenario.id,
            scenario=scenario_at,
            max_role_tokens=budget.per_event,
        )
        changelog = Changelog(
            store,
            run_id=self.run_id,
            scenario_id=cfg.scenario.id,
            path=self.run_dir / "changelog.md",
            reporter=reporter,
        )
        if resume:
            changelog.rewrite()
        normal = ForecastingHandler(
            OrchestratedHandler(orch, executor, budget=meter.usage, store=store),
            forecaster,
            changelog,
            panel,
        )
        degraded = ForecastingHandler(  # the panel's code gates still run; LLM judges wait
            OrchestratedHandler(rule, executor, budget=meter.usage, store=store),
            forecaster,
            changelog,
            panel,
        )
        # A fresh run's first day includes the initial pass (approved Q1); a resumed day starts
        # at the checkpoint's totals.
        day = (
            _Day(now.date(), calls_at_start=meter.usage().llm_calls, tokens_at_start=_tokens(meter))
            if resume
            else _Day(now.date())
        )

        degraded_reason = DEGRADED_REASON

        def stop_if_capped(t: datetime) -> None:
            if not s.stop_on_budget:
                return
            reason = meter.exhausted_run_cap or meter.exhausted_day_cap
            if reason is None:
                return
            try:
                latest_day_checkpoint(self.run_dir)
                resumable = True
            except ReplayError:
                resumable = False
            log.warning("%s: %s reached at %s; stopping", self.run_id, reason, iso(t))
            raise ReplayBudgetReached(reason, t, resumable=resumable)

        if not resume:
            stop_if_capped(now)  # the opening pass used the cap up

        def handler_for(t: datetime) -> ForecastingHandler:
            nonlocal degraded_reason
            stop_if_capped(t)
            if day.degraded_at is None and (meter.run_exhausted or meter.day_exhausted):
                day.degraded_at = t
                run_out = meter.run_exhausted
                degraded_reason = RUN_DEGRADED_REASON if run_out else DEGRADED_REASON
                log.warning(
                    "%s: %s at %s; rule orchestrator, no LLM roles until %s",
                    self.run_id,
                    degraded_reason,
                    iso(t),
                    "the end of the run" if run_out else "the next day",
                )
            if day.degraded_at is not None:
                executor.roles_disabled = degraded_reason
                changelog.reporter_disabled = degraded_reason
                return degraded
            executor.roles_disabled = None
            changelog.reporter_disabled = None
            return normal

        class _Handler:
            async def __call__(self, routed: RoutedEvent) -> None:
                h = handler_for(routed.event.created_at)
                meter.start_event(routed.event.id)
                try:
                    await h(routed)
                finally:
                    meter.end_event()
                day.handled += 1

        router = Router(
            store,
            self.data,
            run_id=self.run_id,
            rules=cfg.scenario.trigger_rules,
            budget=meter.usage,
            unassigned_docs=cfg.research.stance_doc_coverage,
        )
        bus = EventBus(store, router, _Handler())
        sources = self._sources(setup)

        async def publish(events: list[Event]) -> None:
            day.seen += len(events)  # an operator's routed event counts like any other
            bus.publish(events)
            await bus.drain()

        bind = getattr(self.control, "bind_operator", None)
        if bind is not None:
            bind(
                OperatorApplier(
                    store,
                    executor=executor,
                    meter=meter,
                    scenario_budget=budget,
                    publish=publish,
                )
            )

        def close_day(at: datetime, name: str | None = None) -> None:
            u = meter.usage()
            rec = ReplayDayRecord(
                run_id=self.run_id,
                day=day.day.isoformat(),
                clock_time=at,
                events_seen=day.seen,
                events_handled=day.handled,
                llm_calls=u.llm_calls - day.calls_at_start,
                tokens=_tokens(meter) - day.tokens_at_start,
                degraded_at=day.degraded_at,
                checkpoint=f"checkpoints/{name or day.day.isoformat()}.sqlite",
                created_at=at,
            )
            store.logs.log_replay_day(rec)
            self._checkpoint(store, name or day.day.isoformat())
            if day.degraded_at is not None:
                manifest["degraded_days"].append(day.day.isoformat())

        clock = ReplayClock(start=now, end=s.end)
        steps = clock.iter_steps(s.step)
        prev = next(steps)
        for now in steps:
            if self.control is not None and not await self.control.before_step(prev, now):
                raise ReplayStopped(f"stopped before {iso(now)}")
            events = collect_events(sources, prev, now)
            day.seen += len(events)
            bus.publish(events)
            await bus.drain()
            if now.date() > day.day:
                close_day(now)
                day = _Day(
                    now.date(),
                    calls_at_start=meter.usage().llm_calls,
                    tokens_at_start=_tokens(meter),
                )
                meter.start_day(now.date())
            if self.control is not None:
                self.control.after_step(now)
            if self.stop_after is not None and now >= self.stop_after:
                raise ReplayInterrupted(f"stopped at {iso(now)} (test hook)")
            prev = now
        close_day(s.end, "final")

        digest = store_digest(store)
        days = store.logs.replay_days(run_id=self.run_id)
        verification = (
            verification_summary(store.objects.as_of(s.end)) if cfg.verify.enabled else {}
        )
        manifest.update(days=len(days), finished=True, digest=digest, verification=verification)
        self._write_manifest(manifest)
        u = meter.usage()
        return ReplayResult(
            run_id=self.run_id,
            run_dir=self.run_dir,
            digest=digest,
            days=days,
            degraded_days=list(manifest["degraded_days"]),
            llm_calls=u.llm_calls,
            tokens=u.tokens_in + u.tokens_out,
            manifest=manifest,
            verification=verification,
        )

    # ================================================================== pieces

    def _panel(
        self,
        store: RunStore,
        meter: LayeredBudgetMeter,
        registry: Any,
        launcher: RoleLauncher,
        executor: DirectiveExecutor,
    ) -> VerifierPanel | None:
        """The verifier panel (phase 4d): revisions and instances go through the executor."""
        cfg = self.cfg
        if not cfg.verify.enabled:
            return None

        def rerun(est: Any, notes: list[str], at: datetime, event: Event, n: int) -> RerunOutcome:
            iid = est.created_by or ""
            [o] = executor.execute(
                [Rerun(instance_id=iid, reason="verifier: revise", notes="\n".join(notes))],
                event=event,
                round=10 + n,  # after the orchestration rounds (at most 3)
                source="verifier",
            )
            if o.status != "executed":
                return RerunOutcome("rejected", 0, "; ".join(o.errors))
            run = o.result.get("run", {})
            return RerunOutcome(str(run.get("status", "done")), int(run.get("steps", 0)))

        def register(iid: str, role: str, est: Any, at: datetime, event: Event) -> None:
            executor.register_verifier(
                iid,
                role,
                outcome_id=est.outcome_id,
                target_id=est.target_id,
                at=at,
                event_id=event.id,
                reason=f"independent double estimate of {est.id} v{est.version}",
            )

        def setup() -> SetupResult:
            if launcher.setup is None:
                raise RuntimeError("the verifier panel ran before the setup")
            return launcher.setup

        return VerifierPanel(
            cfg,
            setup=setup,
            data=self.data,
            store=store,
            llm=self.llm,
            budget=meter,
            registry=registry,
            run_id=self.run_id,
            rerun=rerun,
            register=register,
            new_instance_id=lambda role: executor.registry.next_id(role),
            llm_disabled=lambda: executor.roles_disabled,
        )

    def _start(
        self,
        store: RunStore,
        meter: LayeredBudgetMeter,
        executor: DirectiveExecutor,
        panel: VerifierPanel | None = None,
        launcher: RoleLauncher | None = None,
    ) -> SetupResult:
        """Setup, the initial research pass, adoption of its instances, first forecasts."""
        s, cfg = self.settings, self.cfg
        if s.initial_pass:
            pr = run_research_pass(
                cfg,
                data=self.data,
                store=store,
                llm=self.llm,
                run_id=self.run_id,
                as_of=s.start,
                max_concurrency=s.max_concurrency,
                budget=meter,
                clock=ReplayClock(start=s.start, end=s.start),
            )
            setup = pr.setup
            why = "initial research pass"
            executor.adopt(
                pr.planner.agent_id,
                Spawn(role="planner", reason=why),
                run=run_summary(pr.planner),
                at=s.start,
            )
            for profile, r in zip(pr.plan.actor_profiles, pr.researchers, strict=True):
                executor.adopt(
                    r.agent_id,
                    Spawn(role="stance_researcher", actor_id=profile.id, reason=why),
                    run=run_summary(r),
                    at=s.start,
                )
            cells = analyst_cells(
                setup.outcomes,
                pr.plan.targets,
                setup.driver_markets,
                cfg.research.analyst_group_size,
            )
            for (outcome, group), r in zip(cells, pr.analysts, strict=True):
                executor.adopt(
                    r.agent_id,
                    Spawn(
                        role="impact_analyst",
                        outcome_id=outcome.id,
                        target_ids=[t.id for t in group],
                        reason=why,
                    ),
                    run=run_summary(r),
                    at=s.start,
                )
            targets = pr.plan.targets
        else:
            setup = set_up(cfg, data=self.data, store=store.objects, as_of=s.start)
            targets = setup.targets
        if cfg.research.opening_market_evidence:  # 7c v2
            self._opening_market_evidence(store, meter, executor, setup)
        if panel is not None:  # phase 4d: the setup pass is verified before its first forecast
            if launcher is not None:
                launcher.setup = setup
            start = Event(
                id=SETUP_EVENT_ID, created_at=s.start, kind="heartbeat", occurred_at=s.start
            )
            panel.review(s.start, start)
        forecaster = Forecaster(
            store,
            self.data,
            scenario_id=cfg.scenario.id,
            rules=cfg.scenario.trigger_rules,
            analysis=cfg.analysis,
            verify=cfg.verify,
        )
        forecaster.update([t.id for t in targets], s.start)
        return setup

    def _reaggregate_fork(
        self,
        store: RunStore,
        manifest: dict[str, Any],
        forecaster: Forecaster,
        setup: SetupResult,
        now: datetime,
    ) -> None:
        """7c v2.1: a fork that runs another scenario file than its parent re-aggregates every
        target at the fork point, so the new settings apply to all of them, not only to those a
        later event touches. Only while the store is still the parent's checkpoint (a resume of
        the fork after its first day skips it). A fork of the same file (its run caps may differ,
        so the config hash may too) writes nothing here."""
        fork = manifest.get("forked_from") or {}
        parent = fork.get("parent_scenario_path")
        if not fork or parent is None or parent == str(self.cfg.source_path):
            return
        if iso(now) != fork.get("clock_time"):
            return
        rw = forecaster.update([t.id for t in setup.targets], now)
        fork["reaggregated"] = {"at": iso(now), "forecasts_changed": len(rw.updates)}
        self._write_manifest(manifest)
        log.info(
            "%s: fork re-aggregated %d forecasts at %s", self.run_id, len(rw.updates), iso(now)
        )

    def _opening_market_evidence(
        self,
        store: RunStore,
        meter: LayeredBudgetMeter,
        executor: DirectiveExecutor,
        setup: SetupResult,
    ) -> None:
        """7c v2: the market attributor once per driver at the start, on the history before it.

        Each run is adopted as a setup instance (like the opening pass's roles), so a later
        market move reruns it. The move condition is waived here only (there is no move yet); the
        regression, placebo and Holm tests apply unchanged (docs/decisions.md "7c v2: the opening
        pass waives the move condition").
        """
        from harness.agents.attributor import run_market_attributor
        from harness.tools import ToolContext

        s, cfg = self.settings, self.cfg
        registry = default_registry(
            exposure_reasoning=cfg.research.exposure_reasoning,
            market_reads=bool(cfg.evidence_contracts),
        )
        for m in setup.driver_markets:
            agent_id = executor.registry.next_id("market_attributor")
            ctx = ToolContext(
                as_of=s.start,
                run_id=self.run_id,
                scenario_id=cfg.scenario.id,
                agent_id=agent_id,
                data=self.data,
                store=store,
                budget=meter,
                clock=ReplayClock(start=s.start, end=s.start),
                analysis=cfg.analysis,
                research=cfg.research,
            )
            result = run_market_attributor(
                m.contract_id,
                scenario=scenario_block(cfg, setup),
                llm=self.llm,
                registry=registry,
                ctx=ctx,
                max_role_tokens=cfg.scenario.budget.per_event,
                keep_recent_results=cfg.research.keep_recent_results,
                notes=[
                    "Opening pass: attribution on the history before the start. There is no "
                    "market move yet, so records marked move_condition_waived passed on the "
                    "regression, placebo and multiple-testing tests alone."
                ],
                opening=True,
            )
            executor.adopt(
                agent_id,
                Spawn(
                    role="market_attributor",
                    contract_id=m.contract_id,
                    reason="opening market evidence",
                ),
                run=run_summary(result),
                at=s.start,
            )

    def _sources(self, setup: SetupResult) -> list[EventSource]:
        s, rules = self.settings, self.cfg.scenario.trigger_rules
        drivers = [DriverRef(m.contract_id, m.venue) for m in setup.driver_markets]
        edits = UserEditSource.from_file(s.edits) if s.edits is not None else UserEditSource([])
        return [
            ResolutionSource(self.data, drivers),
            MarketMoveDetector(self.data, drivers, rules),
            NewSourceSource(self.data),
            edits,
            HeartbeatSource(start=s.start, every=rules.heartbeat),
        ]


def latest_day_checkpoint(run_dir: Path) -> Path:
    folder = run_dir / "checkpoints"
    days = (
        sorted(p for p in folder.glob("*.sqlite") if p.stem != "final") if folder.exists() else []
    )
    if not days:
        raise ReplayError(f"no day checkpoint in {folder}")
    return days[-1]


def fork_run(
    parent_dir: Path, run_dir: Path, *, end: datetime, orchestrator: OrchestratorKind
) -> dict[str, Any]:
    """Prepare ``run_dir`` to continue ``parent_dir``'s replay from its latest day checkpoint.

    A fork is a resume into a new folder with a new end (and orchestrator): the parent's
    checkpoint and manifest are copied, the manifest gets the new settings and a
    ``forked_from`` record (folder, checkpoint, clock time, the parent's LLM calls and tokens
    up to it), and the store keeps the parent's internal run id (``run_id`` in the manifest), so
    the router, the role registry and the budget meter rebuild from the logs exactly as on a
    resume. Run the result with ``ReplayRunner(..., run_id=manifest["run_id"]).run(resume=True)``.
    The parent is never changed. (Phase 4e: reuse a saved opening research pass.)
    """
    end = ensure_utc(end)
    src_manifest = parent_dir / "run_manifest.json"
    if not src_manifest.is_file():
        raise ReplayError(f"{parent_dir}: no run_manifest.json to fork")
    if run_dir.exists() and any(run_dir.iterdir()):
        raise ReplayError(f"{run_dir} already exists; choose a new run id")
    parent: dict[str, Any] = json.loads(src_manifest.read_text(encoding="utf-8"))
    checkpoint = latest_day_checkpoint(parent_dir)
    store = RunStore.open(checkpoint, scenario_id=parent["scenario_id"])
    try:
        days = store.logs.replay_days(run_id=parent["run_id"])
        if not days:
            raise ReplayError(f"{checkpoint.name} has no replay_days row")
        clock = days[-1].clock_time
        calls = store.logs.llm_calls(run_id=parent["run_id"])
    finally:
        store.close()
    if clock >= end:
        raise ReplayError(
            f"the parent's checkpoint is at {iso(clock)}, not before the end {iso(end)}"
        )
    (run_dir / "checkpoints").mkdir(parents=True)
    src, dst = (
        sqlite3.connect(checkpoint),
        sqlite3.connect(run_dir / "checkpoints" / checkpoint.name),
    )
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    manifest = {
        **parent,
        "end": iso(end),
        "orchestrator": orchestrator,
        "finished": False,
        "digest": None,
        "resumes": [],
        "forked_from": {
            "run": parent_dir.name,
            "checkpoint": checkpoint.name,
            "clock_time": iso(clock),
            "llm_calls": len(calls),
            "tokens": sum((c.tokens_in or 0) + (c.tokens_out or 0) for c in calls),
        },
    }
    (run_dir / "run_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def _tokens(meter: LayeredBudgetMeter) -> int:
    u = meter.usage()
    return u.tokens_in + u.tokens_out


__all__ = [
    "ReplayError",
    "ReplayBudgetReached",
    "ReplayInterrupted",
    "ReplayStopped",
    "StepControl",
    "ReplayResult",
    "ReplayRunner",
    "ReplaySettings",
    "load_setup",
]
