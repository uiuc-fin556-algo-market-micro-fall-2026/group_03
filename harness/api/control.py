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
from harness.core.scenario_config import ScenarioConfigError, load_scenario
from harness.core.timeutils import UtcDatetime
from harness.runtime.worker import RUN_ID_PATTERN, LaunchSpec
from harness.store.control import FINAL_STATES, Command, ControlStore, Status, wall_now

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


class CommandOut(BaseModel):
    seq: int
    kind: str
    source: str
    created_at: datetime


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
            commands=[CommandOut(**x.model_dump()) for x in cmds],
            allowed=_allowed(state, alive),
        )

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
