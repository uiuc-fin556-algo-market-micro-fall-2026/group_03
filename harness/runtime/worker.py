"""The replay worker (phase-5.md §5b): one replay, in its own process, steered through the run's
command table (``control.sqlite``) so that a page reload or an API restart doesn't stop it.

``runs/<run_id>/launch.json`` (written by the API) says what to replay. :func:`run_worker` runs it
with a :class:`WorkerControl` as the runner's step control:

- **pause** waits before the next clock step (an event already being handled finishes first);
- **step** (while paused) lets exactly one clock step run, then pauses again;
- **resume** continues; **stop** ends the run before its next step. Stop is final.
- **speed**: simulated hours per wall-clock second (``0``: as fast as possible). Between steps the
  worker waits ``step / speed``, measured from the end of the previous step.

While it waits it keeps polling commands and writes a heartbeat status row, so the API can tell a
live worker from a dead one. If the run folder already holds a store (the worker died and the API
relaunched it), the replay resumes from its last daily checkpoint (docs/decisions.md
"Replay control": up to a simulated day is redone).

The worker never writes to the run store itself: control only decides when steps run.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from harness.core.scenario_config import (
    ScenarioConfig,
    load_scenario,
    overridden_hash,
    with_budget_overrides,
)
from harness.core.timeutils import UtcDatetime
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.runtime.operator import OperatorApplier, parse_action
from harness.runtime.replay import ReplayRunner, ReplaySettings, ReplayStopped
from harness.store.control import Clock, Command, ControlStore, Result, Status, wall_now

log = logging.getLogger(__name__)

RUN_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
Sleep = Callable[[float], Awaitable[None]]


class LaunchSpec(BaseModel):
    """What one worker replays. Written by the API as ``launch.json``; validated again here."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: Annotated[str, Field(pattern=RUN_ID_PATTERN)]
    scenario_path: str
    start: UtcDatetime
    end: UtcDatetime
    step_seconds: int = Field(default=3600, ge=60)
    orchestrator: Literal["rule", "llm"] = "rule"
    speed: float = Field(default=1.0, ge=0.0)  # simulated hours per wall-clock second; 0: max
    max_llm_calls: int = Field(gt=0)
    max_tokens: int = Field(gt=0)
    start_paused: bool = False

    @model_validator(mode="after")
    def _window(self) -> LaunchSpec:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self

    @property
    def overrides(self) -> dict[str, int]:
        return {"max_llm_calls_per_run": self.max_llm_calls, "max_tokens_per_run": self.max_tokens}

    def config(self) -> tuple[ScenarioConfig, str]:
        """The scenario with the run's caps, and the run's config hash (file plus caps)."""
        path = Path(self.scenario_path)
        cfg = with_budget_overrides(load_scenario(path, created_at=self.start), self.overrides)
        return cfg, overridden_hash(path.read_bytes(), self.overrides)


def read_spec(run_dir: Path) -> LaunchSpec:
    return LaunchSpec.model_validate_json((run_dir / "launch.json").read_text(encoding="utf-8"))


class WorkerControl:
    """The runner's :class:`~harness.runtime.replay.StepControl`, driven by the command table."""

    def __init__(
        self,
        control: ControlStore,
        spec: LaunchSpec,
        *,
        now: Clock = wall_now,
        sleep: Sleep = asyncio.sleep,
        poll: float = 0.2,
        heartbeat: float = 2.0,
        pid: int | None = None,
    ) -> None:
        self.control, self.spec = control, spec
        self._now, self._sleep, self._poll, self._heartbeat = now, sleep, poll, heartbeat
        self.pid = pid
        self.state: Literal["running", "paused"] = "paused" if spec.start_paused else "running"
        self.stopping = False
        self._one_step = False  # a "step" command: run one step, then pause
        self.clock: datetime | None = None
        self.steps_done = 0
        self.last_command = 0
        self._last_beat: datetime | None = None
        self._step_ended: datetime | None = None
        self._pending: list[Command] = []  # operator actions not applied yet (phase 5e)
        self._applier: OperatorApplier | None = None
        handled = control.status()
        if handled is not None:  # a relaunch: commands before it were already handled
            self.last_command = handled.last_command

    # ------------------------------------------------------------------ status

    def write(self, state: str, error: str | None = None) -> None:
        self.control.write_status(
            Status(
                state=state,  # type: ignore[arg-type]
                clock=self.clock,
                steps_done=self.steps_done,
                pid=self.pid,
                last_command=self.last_command,
                error=error,
                created_at=self._now(),
            )
        )
        self._last_beat = self._now()

    def _beat(self) -> None:
        if self._last_beat is None or (self._now() - self._last_beat).total_seconds() >= (
            self._heartbeat
        ):
            self.write(self.state)

    # ------------------------------------------------------------------ commands

    def apply(self, cmd: Command) -> None:
        if cmd.kind == "operator":
            self._pending.append(cmd)
        elif cmd.kind == "stop":
            self.stopping = True
        elif cmd.kind == "pause":
            self.state, self._one_step = "paused", False
        elif cmd.kind == "resume":
            self.state, self._one_step = "running", False
        elif cmd.kind == "step" and self.state == "paused":
            self._one_step = True
        self.last_command = cmd.seq

    def poll(self) -> bool:
        """Apply new commands; True when the state changed."""
        before = (self.state, self.stopping, self._one_step)
        for cmd in self.control.commands(after=self.last_command):
            self.apply(cmd)
        changed = before != (self.state, self.stopping, self._one_step)
        if changed:
            self.write(self.state)
        return changed

    # ------------------------------------------------------------------ operator actions

    def bind_operator(self, applier: OperatorApplier) -> None:
        """Called by the runner once its executor, meter and bus exist. Operator commands that a
        crash or a stop left unapplied (handled but with no result, or applied but their event
        lost with a day restored from its checkpoint) are queued again, oldest first."""
        self._applier = applier
        latest = {r.seq: r for r in self.control.results()}
        queued = {c.seq for c in self._pending}
        redo = []
        for cmd in self.control.commands():
            if cmd.kind != "operator" or cmd.seq > self.last_command or cmd.seq in queued:
                continue
            r = latest.get(cmd.seq)
            if r is None or (
                r.status == "applied" and r.event_id and not applier.has_event(r.event_id)
            ):
                redo.append(cmd)
        self._pending = redo + self._pending

    async def apply_operator(self, at: datetime) -> None:
        """Apply the queued operator actions at replay clock ``at``; record each result."""
        if self._applier is None:
            return
        while self._pending:
            cmd = self._pending.pop(0)
            try:
                action = parse_action(cmd.action or {})
            except ValidationError as exc:
                res = Result(
                    seq=cmd.seq,
                    status="rejected",
                    errors=[e["msg"] for e in exc.errors()],
                    created_at=self._now(),
                )
            else:
                done = await self._applier.apply(cmd.seq, action, at)
                res = Result(
                    seq=cmd.seq,
                    status=done.status,
                    errors=list(done.errors),
                    event_id=done.event_id,
                    clock=at,
                    details=done.details,
                    created_at=self._now(),
                )
            self.control.add_result(res)

    # ------------------------------------------------------------------ the hook

    def _pace(self) -> float:
        """Wall seconds still to wait before the next step at the chosen speed."""
        if self.spec.speed <= 0 or self._step_ended is None:
            return 0.0
        target = timedelta(seconds=self.spec.step_seconds / 3600 / self.spec.speed)  # wall time
        return max((self._step_ended + target - self._now()).total_seconds(), 0.0)

    async def before_step(self, prev: datetime, now: datetime) -> bool:
        self.poll()
        await self.apply_operator(prev)
        while not self.stopping:
            if self._one_step:
                break  # a single step runs at once, without pacing
            if self.state == "paused":
                self._beat()
                await self._sleep(self._poll)
                self.poll()
                await self.apply_operator(prev)  # while paused, at the clock reached
                continue
            wait = self._pace()
            if wait <= 0:
                break
            self._beat()
            await self._sleep(min(wait, self._poll))
            self.poll()
        return not self.stopping

    def after_step(self, now: datetime) -> None:
        self.clock = now
        self.steps_done += 1
        if self._one_step:
            self._one_step = False
            self.state = "paused"
        self._step_ended = self._now()
        self.write(self.state)


def run_worker(
    run_dir: Path,
    *,
    llm: LLMClient,
    data_for: Callable[[ScenarioConfig], DataSource],
    now: Clock = wall_now,
    sleep: Sleep = asyncio.sleep,
    poll: float = 0.2,
    heartbeat: float = 2.0,
    git_commit: str | None = None,
) -> str:
    """Run the replay in ``run_dir``; returns the final state (finished / stopped / failed)."""
    control = ControlStore(run_dir / "control.sqlite")
    try:
        spec = read_spec(run_dir)
        wc = WorkerControl(
            control, spec, now=now, sleep=sleep, poll=poll, heartbeat=heartbeat, pid=os.getpid()
        )
        wc.write("starting")
        try:
            cfg, chash = spec.config()
            runner = ReplayRunner(
                cfg,
                data=data_for(cfg),
                llm=llm,
                run_dir=run_dir,
                run_id=spec.run_id,
                settings=ReplaySettings(
                    start=spec.start,
                    end=spec.end,
                    step=timedelta(seconds=spec.step_seconds),
                    orchestrator=spec.orchestrator,
                ),
                git_commit=git_commit,
                config_hash=chash,
                control=wc,
            )
            wc.write(wc.state)
            runner.run(resume=(run_dir / "store.sqlite").exists())
        except ReplayStopped:
            wc.write("stopped")
            return "stopped"
        except Exception as exc:  # reported in the status; the traceback goes to the log
            log.exception("replay worker %s failed", spec.run_id)
            wc.write("failed", error=f"{type(exc).__name__}: {exc}"[:500])
            return "failed"
        wc.write("finished")
        return "finished"
    finally:
        control.close()
