"""The command table of one run: ``runs/<run_id>/control.sqlite`` (phase-5.md §5b).

The API and the replay worker are separate processes; they talk only through this file. Kept
apart from ``store.sqlite`` so the run store stays exactly what the replay wrote (its digest is
unchanged by pausing). Two append-only tables (docs/decisions.md "Replay control"):

- ``commands``: what an operator asked (``pause``, ``resume``, ``step``, ``stop``, and from phase
  5e ``operator``, an action with its body: budget, redirect, flag or withdraw a flag), in ``seq``
  order, with who (``source: user``) and when (wall clock). The worker reads the ones after the
  last it handled.
- ``status``: what the worker reports (state, replay clock, pid, heartbeat, error). The latest
  row is the current state.
- ``results`` (phase 5e): what became of each ``operator`` command: applied (with the run-store
  event that records it and the replay clock it was applied at) or rejected (with why).

Times here are **wall-clock** UTC (the control plane), unlike the run store's replay-clock times.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from harness.core.timeutils import UtcDatetime
from harness.store.schema import CONNECTION_PRAGMAS, READ_TIMEOUT, _append_only_ddl, ts

CommandKind = Literal["pause", "resume", "step", "stop", "operator"]
WorkerState = Literal["starting", "running", "paused", "stopped", "finished", "failed"]
FINAL_STATES: frozenset[str] = frozenset({"stopped", "finished", "failed"})
Clock = Callable[[], datetime]


def wall_now() -> datetime:
    return datetime.now(UTC)


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)


class Command(_Record):
    seq: Annotated[int, Field(ge=1)]
    kind: CommandKind
    source: Literal["user"] = "user"
    created_at: UtcDatetime
    action: dict[str, Any] | None = None  # kind "operator": the action (harness.runtime.operator)


class Result(_Record):
    """What the worker did with one ``operator`` command."""

    seq: Annotated[int, Field(ge=1)]  # the command's seq
    status: Literal["applied", "rejected"]
    errors: list[str] = Field(default_factory=list)
    event_id: str | None = None  # the run-store event recording it (applied)
    clock: UtcDatetime | None = None  # the replay clock it was applied at
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: UtcDatetime  # wall clock


class Status(_Record):
    state: WorkerState
    clock: UtcDatetime | None = None  # the replay clock the worker has reached
    steps_done: Annotated[int, Field(ge=0)] = 0
    pid: int | None = None
    last_command: int = Field(default=0, ge=0)  # the seq of the last command handled
    error: str | None = None
    created_at: UtcDatetime  # wall clock; the heartbeat


_DDL = (
    """CREATE TABLE IF NOT EXISTS commands (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS status (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS results (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL
)""",
)


class ControlStore:
    """One run's command table. Safe to open from the API and the worker at once."""

    def __init__(self, path: Path, *, readonly: bool = False) -> None:
        self.path = path
        self._lock = threading.RLock()
        if readonly:  # a reader (status, the live feed): no schema statements, no write lock
            self._conn = sqlite3.connect(
                f"{path.resolve().as_uri()}?mode=ro",
                uri=True,
                isolation_level=None,
                check_same_thread=False,
                timeout=READ_TIMEOUT,
            )
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        # timeout: the other process may hold the write lock for a moment
        self._conn = sqlite3.connect(
            path, isolation_level=None, check_same_thread=False, timeout=30
        )
        with self._lock:
            for pragma in CONNECTION_PRAGMAS:
                self._conn.execute(pragma)
            self._conn.execute("BEGIN IMMEDIATE")
            for stmt in _DDL:
                self._conn.execute(stmt)
            for table in ("commands", "status", "results"):
                for stmt in _append_only_ddl(table):
                    self._conn.execute(stmt)
            self._conn.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _insert(self, table: str, key: str, at: datetime, body_of: Callable[[int], str]) -> int:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                seq = int(
                    self._conn.execute(f"SELECT COALESCE(MAX(seq), 0) + 1 FROM {table}").fetchone()[
                        0
                    ]
                )
                self._conn.execute(
                    f"INSERT INTO {table} (seq, {'kind' if table == 'commands' else 'state'}, "
                    "created_at, body) VALUES (?, ?, ?, ?)",
                    (seq, key, ts(at), body_of(seq)),
                )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
            return seq

    def add_command(
        self, kind: CommandKind, *, action: dict[str, Any] | None = None, now: Clock = wall_now
    ) -> Command:
        if (kind == "operator") != (action is not None):
            raise ValueError("an operator command needs an action, and only it has one")
        at = now()
        cmd: list[Command] = []

        def body(seq: int) -> str:
            cmd.append(Command(seq=seq, kind=kind, created_at=at, action=action))
            return cmd[0].model_dump_json()

        self._insert("commands", kind, at, body)
        return cmd[0]

    def commands(self, *, after: int = 0) -> list[Command]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT body FROM commands WHERE seq > ? ORDER BY seq", (after,)
            ).fetchall()
        return [Command.model_validate_json(r[0]) for r in rows]

    def add_result(self, result: Result) -> None:
        self._insert(
            "results", result.status, result.created_at, lambda _: result.model_dump_json()
        )

    def results(self) -> list[Result]:
        """Every operator result, oldest first (empty for a command table from before 5e)."""
        with self._lock:
            try:
                rows = self._conn.execute("SELECT body FROM results ORDER BY seq").fetchall()
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc):
                    return []
                raise
        return [Result.model_validate_json(r[0]) for r in rows]

    def write_status(self, status: Status) -> None:
        self._insert("status", status.state, status.created_at, lambda _: status.model_dump_json())

    def status(self) -> Status | None:
        with self._lock:
            row = self._conn.execute("SELECT body FROM status ORDER BY seq DESC LIMIT 1").fetchone()
        return Status.model_validate_json(row[0]) if row else None

    def statuses(self) -> list[Status]:
        with self._lock:
            rows = self._conn.execute("SELECT body FROM status ORDER BY seq").fetchall()
        return [Status.model_validate_json(r[0]) for r in rows]
