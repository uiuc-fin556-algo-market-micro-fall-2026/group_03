"""Replay control (phase-5.md §5b): start a replay in a worker process and steer it.

``POST /runs`` validates the request, writes ``runs/<run_id>/launch.json`` and a first status row,
and starts a worker through a :class:`Launcher` (production: a detached ``scripts/replay_worker.py``
subprocess, so an API restart or page reload doesn't stop it). ``pause`` / ``resume`` / ``step`` /
``DELETE`` append commands to the run's ``control.sqlite``; the worker applies them between clock
steps. Invalid moves are 409. ``resume`` on a run whose worker is gone relaunches it from its last
daily checkpoint.

Liveness is a process check, not a heartbeat: during a step the worker may be busy for minutes
(LLM calls) without writing anything. Responses never hold a path or an environment value.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Protocol

from fastapi import FastAPI
from fastapi import Path as PathParam
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harness.api.runs import ApiError
from harness.core.models import Budget
from harness.core.scenario_config import ScenarioConfigError, load_scenario
from harness.core.timeutils import UtcDatetime
from harness.runtime.directives import VERIFIER_ROLES
from harness.runtime.instances import RoleRegistry
from harness.runtime.operator import budget_in_force, check_action, parse_action
from harness.runtime.worker import RUN_ID_PATTERN, LaunchSpec
from harness.store import RunStore
from harness.store.control import FINAL_STATES, Command, ControlStore, Result, Status, wall_now
from harness.verify.accepted import claim_flags

NOTES = (
    "Stop is final: a stopped run stays readable but can't be restarted.",
    "If the worker dies, resume relaunches it from the run's last daily checkpoint: up to one "
    "simulated day is redone, and its LLM calls are spent again. A run that dies before its first "
    "checkpoint (the first UTC midnight) can't be resumed.",
)
REPO = Path(__file__).resolve().parents[2]
RUN_ID_RE = re.compile(RUN_ID_PATTERN)
SCENARIO_NAME_PATTERN = r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}\.ya?ml$"
WORKER_SCRIPT = REPO / "scripts" / "replay_worker.py"
RunId = Annotated[str, PathParam(pattern=RUN_ID_PATTERN)]


# ------------------------------------------------------------------ launchers


class Launcher(Protocol):
    def launch(self, run_dir: Path) -> int:
        """Start a worker for ``run_dir``; returns its pid."""
        ...

    def alive(self, pid: int) -> bool: ...


def pid_alive(pid: int) -> bool:
    """A live, non-zombie process with this pid (Linux /proc, else a signal-0 probe)."""
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        try:
            return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class SubprocessLauncher:
    """``python scripts/replay_worker.py --run-dir <dir>`` in its own session, output to
    ``<dir>/worker.log``. Children of this API are reaped through their Popen objects."""

    def __init__(self, python: str = sys.executable, script: Path = WORKER_SCRIPT) -> None:
        self.python, self.script = python, script
        self._procs: dict[int, subprocess.Popen[bytes]] = {}

    def launch(self, run_dir: Path) -> int:
        log = (run_dir / "worker.log").open("ab")
        proc = subprocess.Popen(
            [self.python, str(self.script), "--run-dir", str(run_dir)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,  # not killed with the API's process group
            cwd=REPO,
        )
        log.close()
        self._procs[proc.pid] = proc
        return proc.pid

    def alive(self, pid: int) -> bool:
        proc = self._procs.get(pid)
        if proc is not None:
            return proc.poll() is None
        return pid_alive(pid)


# ------------------------------------------------------------------ request and status models


class RunRequest(BaseModel):
    """``POST /runs``. Both LLM caps are required: a run's research roles spend real LLM calls."""

    model_config = ConfigDict(extra="forbid")

    # a plain file name in the scenario folder, e.g. "midterms_2026_synthetic.yaml": no path
    scenario: Annotated[str, Field(pattern=SCENARIO_NAME_PATTERN)]
    start: UtcDatetime
    end: UtcDatetime
    step_seconds: int = Field(default=3600, ge=60)
    orchestrator: Literal["rule", "llm"] = "rule"
    speed: float = Field(default=1.0, ge=0.0)  # simulated hours per wall-clock second; 0: max
    max_llm_calls: int = Field(gt=0)
    max_tokens: int = Field(gt=0)
    run_id: Annotated[str, Field(pattern=RUN_ID_PATTERN)] | None = None
    start_paused: bool = False


class BudgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    per_day: int | None = Field(default=None, gt=0)
    max_llm_calls_per_day: int | None = Field(default=None, gt=0)
    reason: str


class RedirectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instance_id: str
    instructions: str
    reason: str


class FlagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str
    reason: str


class ResolveRequest(BaseModel):
    """Phase 5g: a person's verdict on an escalation. Accept is refused (422) when a code gate
    failed in the escalated review."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["accept", "reject"]
    reason: str


OPERATOR_NOTES = (
    "Actions are applied by the replay worker at the replay clock it has reached (also while "
    "paused) and recorded as user edits; the AI reasoning view and the changelog show them.",
    "The per-day budget can be lowered, or restored up to the scenario's value; never raised "
    "past it.",
    "An escalation can be accepted or rejected with a reason; accept is refused when a code gate "
    "failed in the escalated review.",
)


class CommandOut(BaseModel):
    seq: int
    kind: str
    source: str  # who: "user" (one person per container; no authentication in phase 5)
    created_at: datetime  # when (wall clock)
    action: dict[str, Any] | None = None  # kind "operator" (phase 5e)
    result: str | None = None  # operator: applied / rejected; absent while queued
    errors: list[str] | None = None
    event_id: str | None = None  # the run-store event recording an applied action
    applied_at: datetime | None = None  # the replay clock it was applied at


class OperatorInstance(BaseModel):
    instance_id: str
    role: str
    direction: str | None = None


class OperatorFlag(BaseModel):
    claim_id: str
    reason: str
    created_at: datetime


class OperatorStateOut(BaseModel):
    """What the operator panel needs (phase 5e): the budget in force and its limits, the role
    instances that can be redirected and the active flags, at the run's clock."""

    run_id: str
    clock: datetime | None = None
    accepting: bool  # operator actions are accepted now
    per_day: int | None = None
    max_llm_calls_per_day: int | None = None
    limits: dict[str, dict[str, int]] = Field(default_factory=dict)  # field -> {min, max}
    instances: list[OperatorInstance] = Field(default_factory=list)
    flags: list[OperatorFlag] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RunStatusOut(BaseModel):
    run_id: str
    controlled: bool  # started through the API (has a command table)
    state: str  # starting / running / paused / stopped / finished / failed / lost / not_controlled
    alive: bool | None = None  # the worker process exists
    clock: datetime | None = None  # the replay clock reached
    steps_done: int | None = None
    error: str | None = None
    updated_at: datetime | None = None  # wall clock of the latest status row
    scenario: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    step_seconds: int | None = None
    orchestrator: str | None = None
    speed: float | None = None
    max_llm_calls: int | None = None
    max_tokens: int | None = None
    commands: list[CommandOut] = Field(default_factory=list)
    allowed: list[str] = Field(default_factory=list)  # the commands that would be accepted now
    notes: list[str] = Field(default_factory=lambda: list(NOTES))


class RunList(BaseModel):
    runs: list[RunStatusOut]


# ------------------------------------------------------------------ helpers


def redact(text: str | None, env: Mapping[str, str]) -> str | None:
    """Mask every environment value of 8+ characters (paths, user names, keys) in ``text``."""
    if text is None:
        return None
    for value in sorted((v for v in env.values() if len(v) >= 8), key=len, reverse=True):
        text = text.replace(value, "[…]")
    return text


def _pid(run_dir: Path) -> int | None:
    try:
        return int((run_dir / "worker.pid").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _allowed(state: str, alive: bool) -> list[str]:
    if state in FINAL_STATES or state == "not_controlled":
        return []
    if not alive:
        return ["resume", "stop"]
    if state == "paused":
        return ["resume", "step", "stop"]
    return ["pause", "stop"]  # starting, running


class Controller:
    def __init__(
        self,
        runs_root: Path,
        launcher: Launcher,
        scenario_roots: Iterable[Path],
        env: Mapping[str, str],
    ) -> None:
        self.runs_root = runs_root
        self.launcher = launcher
        self.scenario_roots = [p.resolve() for p in scenario_roots]
        self.env = env

    # -------------------------------------------------------------- reading

    def _dir(self, run_id: str) -> Path:
        return self.runs_root / run_id

    def _spec(self, run_dir: Path) -> LaunchSpec | None:
        path = run_dir / "launch.json"
        return LaunchSpec.model_validate_json(path.read_text("utf-8")) if path.is_file() else None

    def status(self, run_id: str) -> RunStatusOut:
        run_dir = self._dir(run_id)
        if not run_dir.is_dir():
            raise ApiError(404, f"no run {run_id!r}")
        if not (run_dir / "control.sqlite").is_file():
            return self._uncontrolled(run_id, run_dir)
        c = ControlStore(run_dir / "control.sqlite", readonly=True)
        try:
            st, cmds = c.status(), c.commands()
            results = {r.seq: r for r in c.results()}  # the latest result per command
        finally:
            c.close()
        spec = self._spec(run_dir)
        state: str = st.state if st else "starting"
        pid = _pid(run_dir)
        alive = pid is not None and self.launcher.alive(pid)
        launching = state == "starting" and pid is None  # between "starting" and worker.pid
        if state not in FINAL_STATES and not alive and not launching:
            state = "lost"
        alive = alive or launching
        return RunStatusOut(
            run_id=run_id,
            controlled=True,
            state=state,
            alive=alive,
            clock=st.clock if st else None,
            steps_done=st.steps_done if st else 0,
            error=redact(st.error if st else None, self.env),
            updated_at=st.created_at if st else None,
            scenario=Path(spec.scenario_path).name if spec else None,
            start=spec.start if spec else None,
            end=spec.end if spec else None,
            step_seconds=spec.step_seconds if spec else None,
            orchestrator=spec.orchestrator if spec else None,
            speed=spec.speed if spec else None,
            max_llm_calls=spec.max_llm_calls if spec else None,
            max_tokens=spec.max_tokens if spec else None,
            commands=[self._command_out(x, results) for x in cmds],
            allowed=_allowed(state, alive),
        )

    @staticmethod
    def _command_out(x: Command, results: dict[int, Result]) -> CommandOut:
        r = results.get(x.seq)
        return CommandOut(
            **x.model_dump(),
            result=r.status if r else None,
            errors=list(r.errors) if r and r.errors else None,
            event_id=r.event_id if r else None,
            applied_at=r.clock if r else None,
        )

    # -------------------------------------------------------------- operator actions

    def _operator_context(
        self, run_id: str
    ) -> tuple[RunStatusOut, Budget, Budget, RunStore | None, datetime | None]:
        st = self.status(run_id)
        spec = self._spec(self._dir(run_id))
        if not st.controlled or spec is None:
            raise ApiError(409, f"run {run_id!r} was started outside the API and can't be steered")
        cfg, _ = spec.config()
        scenario = cfg.scenario.budget
        path = self._dir(run_id) / "store.sqlite"
        store = RunStore.open(path, scenario_id="", readonly=True) if path.is_file() else None
        if store is not None and not store.db.schema_ready():
            store.close()
            store = None
        # paused before its first step: the setup pass ran at the start, so that is the clock
        clock = st.clock or (spec.start if store is not None else None)
        current = scenario
        if store is not None and clock is not None:
            current = budget_in_force(scenario, store.objects.as_of(clock))
        return st, scenario, current, store, clock

    def operator(self, run_id: str, body: dict[str, Any]) -> RunStatusOut:
        """Validate an operator action by code and queue it in control.sqlite."""
        try:
            action = parse_action(body)
        except ValidationError as exc:
            raise ApiError(422, "; ".join(e["msg"] for e in exc.errors())) from None
        st, scenario, current, store, clock = self._operator_context(run_id)
        try:
            if st.state in FINAL_STATES:
                raise ApiError(409, f"run {run_id!r} is {st.state}; it takes no more actions")
            if store is None or clock is None:
                raise ApiError(409, f"run {run_id!r} has not reached its first step yet")
            errs = check_action(
                action,
                view=store.objects.as_of(clock),
                registry=RoleRegistry.from_store(store, run_id),
                scenario=scenario,
                current=current,
                escalations=[
                    e for e in store.logs.escalations(run_id=run_id) if e.created_at <= clock
                ],
            )
        finally:
            if store is not None:
                store.close()
        if errs:
            raise ApiError(422, "; ".join(errs))
        c = ControlStore(self._dir(run_id) / "control.sqlite")
        try:
            c.add_command("operator", action=action.model_dump(mode="json"))
        finally:
            c.close()
        return self.status(run_id)

    def operator_state(self, run_id: str) -> OperatorStateOut:
        st, scenario, current, store, clock = self._operator_context(run_id)
        accepting = st.state not in FINAL_STATES and store is not None and clock is not None
        out = OperatorStateOut(
            run_id=run_id,
            clock=clock,
            accepting=accepting,
            per_day=current.per_day,
            max_llm_calls_per_day=current.max_llm_calls_per_day,
            limits={
                "per_day": {"min": current.per_event, "max": scenario.per_day},
                "max_llm_calls_per_day": {
                    "min": current.max_llm_calls_per_event,
                    "max": scenario.max_llm_calls_per_day,
                },
            },
            notes=list(OPERATOR_NOTES),
        )
        if store is None or clock is None:
            return out
        try:
            reg = RoleRegistry.from_store(store, run_id)
            out.instances = [
                OperatorInstance(instance_id=i.instance_id, role=i.role, direction=i.direction)
                for i in reg.live()
                if i.role not in VERIFIER_ROLES
            ]
            view = store.objects.as_of(clock)
            out.flags = [
                OperatorFlag(claim_id=f.claim_id, reason=f.reason, created_at=f.created_at)
                for f in claim_flags(view).values()
            ]
        finally:
            store.close()
        return out

    def _uncontrolled(self, run_id: str, run_dir: Path) -> RunStatusOut:
        path = run_dir / "run_manifest.json"
        m: dict[str, Any] = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        return RunStatusOut(
            run_id=run_id,
            controlled=False,
            state="finished" if m.get("finished") else "not_controlled",
            orchestrator=m.get("orchestrator"),
            notes=["Started outside the API (make replay); it can be read but not steered."],
        )

    def runs(self) -> RunList:
        if not self.runs_root.is_dir():
            return RunList(runs=[])
        ids = sorted(
            p.name
            for p in self.runs_root.iterdir()
            if p.is_dir()
            and RUN_ID_RE.fullmatch(p.name)
            and ((p / "store.sqlite").exists() or (p / "control.sqlite").exists())
        )
        return RunList(runs=[self.status(i) for i in ids])

    # -------------------------------------------------------------- starting

    def _scenario_file(self, name: str) -> Path:
        for root in self.scenario_roots:
            path = (root / name).resolve()
            if path.is_relative_to(root) and path.suffix in (".yaml", ".yml") and path.is_file():
                return path
        raise ApiError(422, f"no scenario {name!r} in the scenario folder")

    def start(self, req: RunRequest) -> RunStatusOut:
        if self.env.get("ANTHROPIC_API_KEY"):
            raise ApiError(
                409,
                "ANTHROPIC_API_KEY is set in the API's environment; remove it (the harness reads "
                "HARNESS_ANTHROPIC_API_KEY only) and restart the API",
            )
        path = self._scenario_file(req.scenario)
        try:
            load_scenario(path, created_at=req.start)
        except ScenarioConfigError as exc:
            raise ApiError(422, f"scenario {req.scenario!r} is not valid: {exc}") from None
        run_id = req.run_id or f"run_{wall_now():%Y%m%dT%H%M%SZ}_{os.urandom(3).hex()}"
        try:
            spec = LaunchSpec(
                run_id=run_id,
                scenario_path=str(path),
                start=req.start,
                end=req.end,
                step_seconds=req.step_seconds,
                orchestrator=req.orchestrator,
                speed=req.speed,
                max_llm_calls=req.max_llm_calls,
                max_tokens=req.max_tokens,
                start_paused=req.start_paused,
            )
        except ValidationError as exc:
            raise ApiError(422, exc.errors()[0]["msg"]) from None
        run_dir = self._dir(run_id)
        try:
            run_dir.mkdir(parents=True)
        except FileExistsError:
            raise ApiError(409, f"run {run_id!r} already exists") from None
        (run_dir / "launch.json").write_text(spec.model_dump_json(indent=2), encoding="utf-8")
        self._launch(run_dir)
        return self.status(run_id)

    def _launch(self, run_dir: Path) -> None:
        """Write "starting" first (the worker's own rows then always come later), launch, and
        record the pid in ``worker.pid``, which liveness reads."""
        c = ControlStore(run_dir / "control.sqlite")
        try:
            last = c.status()
            c.write_status(
                Status(
                    state="starting",
                    clock=last.clock if last else None,
                    steps_done=last.steps_done if last else 0,
                    last_command=last.last_command if last else 0,
                    created_at=wall_now(),
                )
            )
        finally:
            c.close()
        try:
            pid = self.launcher.launch(run_dir)
        except Exception as exc:
            c = ControlStore(run_dir / "control.sqlite")
            try:
                c.write_status(
                    Status(
                        state="failed", error=f"launch failed: {exc}"[:500], created_at=wall_now()
                    )
                )
            finally:
                c.close()
            raise ApiError(500, "the worker could not be started; see the run status") from None
        tmp = run_dir / "worker.pid.tmp"
        tmp.write_text(str(pid), encoding="utf-8")
        tmp.replace(run_dir / "worker.pid")  # atomic: a reader never sees a half-written pid

    # -------------------------------------------------------------- commands

    def command(
        self, run_id: str, kind: Literal["pause", "resume", "step", "stop"]
    ) -> RunStatusOut:
        st = self.status(run_id)
        if not st.controlled:
            raise ApiError(409, f"run {run_id!r} was started outside the API and can't be steered")
        if kind not in st.allowed:
            raise ApiError(
                409,
                f"can't {kind} a run that is {st.state} "
                f"(allowed: {', '.join(st.allowed) or 'none'})",
            )
        run_dir = self._dir(run_id)
        c = ControlStore(run_dir / "control.sqlite")
        try:
            c.add_command(kind)
            if not st.alive and kind == "stop":  # nobody to hear it: record the final state
                last = c.status()
                c.write_status(
                    Status(
                        state="stopped",
                        clock=last.clock if last else None,
                        steps_done=last.steps_done if last else 0,
                        last_command=c.commands()[-1].seq,
                        created_at=wall_now(),
                    )
                )
        finally:
            c.close()
        if kind == "resume" and not st.alive:
            if not (run_dir / "checkpoints").is_dir():
                raise ApiError(409, NOTES[1])
            self._launch(run_dir)
        return self.status(run_id)


def add_control_routes(app: FastAPI, controller: Controller) -> None:
    no_none: dict[str, Any] = {"response_model_exclude_none": True}

    @app.post("/runs", response_model=RunStatusOut, status_code=201, **no_none)
    def start_run(req: RunRequest) -> RunStatusOut:
        """Start a replay in a worker process. Both LLM caps are required."""
        return controller.start(req)

    @app.get("/runs", response_model=RunList, **no_none)
    def list_runs() -> RunList:
        return controller.runs()

    @app.get("/runs/{run_id}", response_model=RunStatusOut, **no_none)
    def run_status(run_id: RunId) -> RunStatusOut:
        return controller.status(run_id)

    @app.post("/runs/{run_id}/pause", response_model=RunStatusOut, **no_none)
    def pause(run_id: RunId) -> RunStatusOut:
        return controller.command(run_id, "pause")

    @app.post("/runs/{run_id}/resume", response_model=RunStatusOut, **no_none)
    def resume(run_id: RunId) -> RunStatusOut:
        return controller.command(run_id, "resume")

    @app.post("/runs/{run_id}/step", response_model=RunStatusOut, **no_none)
    def step(run_id: RunId) -> RunStatusOut:
        return controller.command(run_id, "step")

    # -------------------------------------------------------------- operator actions (5e)

    @app.get("/runs/{run_id}/operator", response_model=OperatorStateOut, **no_none)
    def operator_state(run_id: RunId) -> OperatorStateOut:
        """The budget in force and its limits, redirectable instances and active flags."""
        return controller.operator_state(run_id)

    @app.post("/runs/{run_id}/budget", response_model=RunStatusOut, **no_none)
    def change_budget(run_id: RunId, req: BudgetRequest) -> RunStatusOut:
        """Change the run's per-day budget (between the per-event cap and the scenario's value)."""
        return controller.operator(
            run_id, {"action": "budget", **req.model_dump(exclude_none=True)}
        )

    @app.post("/runs/{run_id}/redirect", response_model=RunStatusOut, **no_none)
    def redirect(run_id: RunId, req: RedirectRequest) -> RunStatusOut:
        """Redirect a live role instance (a redirect directive, source user)."""
        return controller.operator(run_id, {"action": "redirect", **req.model_dump()})

    @app.post("/runs/{run_id}/flags", response_model=RunStatusOut, **no_none)
    def flag_claim(run_id: RunId, req: FlagRequest) -> RunStatusOut:
        """Flag a claim as wrong: estimates citing it are held out until re-reviewed."""
        return controller.operator(run_id, {"action": "flag_claim", **req.model_dump()})

    @app.post("/runs/{run_id}/flags/withdraw", response_model=RunStatusOut, **no_none)
    def withdraw_flag(run_id: RunId, req: FlagRequest) -> RunStatusOut:
        """Withdraw a flag (a new version of it); the held estimates are released."""
        return controller.operator(run_id, {"action": "withdraw_flag", **req.model_dump()})

    @app.post(
        "/runs/{run_id}/escalations/{escalation_id}/resolve",
        response_model=RunStatusOut,
        **no_none,
    )
    def resolve_escalation(
        run_id: RunId,
        escalation_id: Annotated[str, PathParam(pattern=r"^esc_[\w.@-]+$", max_length=300)],
        req: ResolveRequest,
    ) -> RunStatusOut:
        """Accept or reject an escalated version (a new version of its review, source user)."""
        body = {"action": "resolve_escalation", "escalation_id": escalation_id, **req.model_dump()}
        return controller.operator(run_id, body)

    @app.delete("/runs/{run_id}", response_model=RunStatusOut, **no_none)
    def stop(run_id: RunId) -> RunStatusOut:
        """Stop the run before its next step. Final."""
        return controller.command(run_id, "stop")


__all__ = [
    "Command",
    "Controller",
    "Launcher",
    "RunRequest",
    "RunStatusOut",
    "SubprocessLauncher",
    "add_control_routes",
    "pid_alive",
]
