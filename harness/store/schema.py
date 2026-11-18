"""Table layout of the run store, and the SQLite connection that holds it.

One table per core object type, primary key ``(id, version)``. Each row holds the validated JSON
of the object (``body``) plus indexed columns: ``id``, ``version``, ``created_at``, ``scenario_id``
and the type's main foreign keys. A ``<table>_current`` view returns the latest version of each id.

SQL is kept portable (standard DDL, plain ``SELECT``), except for the block marked
"SQLite dialect" below, which is what a later Postgres store must re-implement.

Timestamps are stored as fixed-width UTC strings (``2026-10-01T12:00:00.000000Z``), so string
order is time order and ``as_of`` filters are plain comparisons.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.core.models import (
    ActorProfile,
    Claim,
    ClaimFlag,
    DriverMarket,
    Event,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    Scenario,
    Verification,
    VersionedModel,
)
from harness.core.timeutils import ensure_utc


def ts(dt: datetime) -> str:
    """A UTC timestamp as the store writes it. Naive datetimes raise ``ValueError``."""
    return ensure_utc(dt).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


Column = Callable[[Any], str | int | None]


@dataclass(frozen=True)
class TableSpec:
    """Where one core object type lives and which of its fields are indexed for ``query``."""

    model: type[VersionedModel]
    table: str
    foreign_keys: dict[str, Column]

    @property
    def view(self) -> str:
        return f"{self.table}_current"

    @property
    def filter_columns(self) -> tuple[str, ...]:
        return ("id", "scenario_id", *self.foreign_keys)


def _field(name: str) -> Column:
    return lambda obj: getattr(obj, name)


OBJECT_SPECS: tuple[TableSpec, ...] = (
    TableSpec(Scenario, "scenarios", {}),
    TableSpec(
        DriverMarket,
        "driver_markets",
        {"contract_id": _field("contract_id"), "outcome_id": _field("outcome_id")},
    ),
    TableSpec(Outcome, "outcomes", {}),
    TableSpec(ActorProfile, "actor_profiles", {}),
    TableSpec(
        ImpactTarget,
        "impact_targets",
        {"target_id": _field("target_id"), "ticker": _field("ticker")},
    ),
    TableSpec(
        Claim,
        "claims",
        {"source_id": _field("source_id"), "created_by": _field("created_by")},
    ),
    TableSpec(
        ImpactEstimate,
        "impact_estimates",
        {
            "outcome_id": _field("outcome_id"),
            "target_id": _field("target_id"),
            "status": _field("status"),
            "created_by": _field("created_by"),
        },
    ),
    TableSpec(
        Forecast,
        "forecasts",
        {
            "target_id": _field("target_id"),
            "status": _field("status"),
            "as_of": lambda obj: ts(obj.as_of),
        },
    ),
    TableSpec(Event, "events", {"kind": _field("kind")}),
    TableSpec(
        MarketEvidence,
        "market_evidence",
        {
            "target_id": _field("target_id"),
            "contract_id": _field("contract_id"),
            "status": _field("status"),
        },
    ),
    TableSpec(
        Verification,
        "verifications",
        {
            "subject_id": _field("subject_id"),
            "target_id": _field("target_id"),
            "outcome": _field("outcome"),
        },
    ),
    # phase 5e: operator flags on claims (a store from before 5e has no such table; readers use
    # harness.verify.accepted.claim_flags, which treats a missing table as no flags)
    TableSpec(ClaimFlag, "claim_flags", {"claim_id": _field("claim_id")}),
)

SPEC_BY_MODEL: dict[type[VersionedModel], TableSpec] = {s.model: s for s in OBJECT_SPECS}
SPEC_BY_PREFIX: dict[str, TableSpec] = {s.model.ID_PREFIX: s for s in OBJECT_SPECS}
OBJECT_TABLES: tuple[str, ...] = tuple(s.table for s in OBJECT_SPECS)

# Call logs (phase-2.md §2a). Each row: indexed columns plus the validated record JSON (``body``).
# ``seq`` is the insertion order, assigned inside the write transaction (ties on created_at are
# common under a replay clock). Record ids are random; log rows are not core objects.
LOG_COLUMNS: dict[str, tuple[str, ...]] = {
    "tool_calls": ("run_id", "created_at", "role", "agent_id", "tool", "ok"),
    "llm_calls": ("run_id", "created_at", "role", "agent_id", "backend", "ok"),
}
NULLABLE = frozenset({"agent_id"})
# Router decisions (phase-3.md §3b): one row per routing of an event, in ``seq`` order. An event
# can be routed more than once (a resume re-polls a step), so the event id is not unique here.
ROUTE_COLUMNS: tuple[str, ...] = ("run_id", "created_at", "event_id", "kind", "status")
# Orchestrator directives (phase-3.md §3c), executed or rejected, and the escalation queue.
DIRECTIVE_COLUMNS: tuple[str, ...] = (
    "run_id",
    "created_at",
    "event_id",
    "kind",
    "status",
    "instance_id",
)
ESCALATION_COLUMNS: tuple[str, ...] = ("run_id", "created_at", "event_id", "status")
# Forecast changelog (phase-3.md §3d): one entry per event that wrote forecast versions.
CHANGELOG_COLUMNS: tuple[str, ...] = ("run_id", "created_at", "event_id", "material")
LOG_TABLES: tuple[str, ...] = (
    "tool_calls",
    "llm_calls",
    "runs",
    "event_routes",
    "directives",
    "escalations",
    "changelog",
    "replay_days",
)
ALL_TABLES: tuple[str, ...] = OBJECT_TABLES + LOG_TABLES


def _object_ddl(spec: TableSpec) -> list[str]:
    fk_cols = "".join(f",\n    {name} TEXT" for name in spec.foreign_keys)
    stmts = [
        f"""CREATE TABLE IF NOT EXISTS {spec.table} (
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    scenario_id TEXT NOT NULL,
    schema_version TEXT NOT NULL{fk_cols},
    body TEXT NOT NULL,
    PRIMARY KEY (id, version)
)""",
        f"""CREATE VIEW IF NOT EXISTS {spec.view} AS
SELECT * FROM {spec.table} AS t
WHERE t.version = (SELECT MAX(v.version) FROM {spec.table} AS v WHERE v.id = t.id)""",
        f"CREATE INDEX IF NOT EXISTS {spec.table}_created_at ON {spec.table} (created_at)",
        f"CREATE INDEX IF NOT EXISTS {spec.table}_scenario_id ON {spec.table} (scenario_id)",
    ]
    stmts += [
        f"CREATE INDEX IF NOT EXISTS {spec.table}_{name} ON {spec.table} ({name})"
        for name in spec.foreign_keys
    ]
    return stmts


# ---------------------------------------------------------------- SQLite dialect
# Append-only guard. Triggers and the PRAGMA below are SQLite syntax; a Postgres store needs its
# own equivalent (e.g. a trigger function, or REVOKE UPDATE, DELETE). The store API has no update
# or delete in any case; this stops raw SQL too. ``recursive_triggers`` makes the DELETE trigger
# fire on ``INSERT OR REPLACE``, which would otherwise delete the old row silently.
# See docs/decisions.md "Object store: append-only guard".

CONNECTION_PRAGMAS = ("PRAGMA recursive_triggers = ON",)
READ_TIMEOUT = 60.0  # seconds a read-only connection waits for a writer (see Database)


def _append_only_ddl(table: str) -> list[str]:
    return [
        f"""CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table}
BEGIN SELECT RAISE(ABORT, 'append-only table {table}: rows cannot be updated'); END""",
        f"""CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table}
BEGIN SELECT RAISE(ABORT, 'append-only table {table}: rows cannot be deleted'); END""",
    ]


# ---------------------------------------------------------------- end of SQLite dialect


def _log_ddl() -> list[str]:
    stmts: list[str] = []
    for table, cols in LOG_COLUMNS.items():
        col_ddl = "".join(
            f",\n    {c} {'INTEGER' if c == 'ok' else 'TEXT'}{'' if c in NULLABLE else ' NOT NULL'}"
            for c in cols
        )
        stmts.append(
            f"""CREATE TABLE IF NOT EXISTS {table} (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL UNIQUE{col_ddl},
    body TEXT NOT NULL
)"""
        )
        stmts.append(f"CREATE INDEX IF NOT EXISTS {table}_run_id ON {table} (run_id)")
    stmts.append(
        """CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    scenario_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL
)"""
    )
    route_ddl = "".join(f",\n    {c} TEXT NOT NULL" for c in ROUTE_COLUMNS)
    stmts.append(
        f"""CREATE TABLE IF NOT EXISTS event_routes (
    seq INTEGER PRIMARY KEY{route_ddl},
    body TEXT NOT NULL
)"""
    )
    stmts += [
        f"CREATE INDEX IF NOT EXISTS event_routes_{c} ON event_routes ({c})"
        for c in ("run_id", "event_id")
    ]
    directive_ddl = "".join(
        f",\n    {c} TEXT{'' if c == 'instance_id' else ' NOT NULL'}" for c in DIRECTIVE_COLUMNS
    )
    stmts.append(
        f"""CREATE TABLE IF NOT EXISTS directives (
    seq INTEGER PRIMARY KEY{directive_ddl},
    body TEXT NOT NULL
)"""
    )
    escalation_ddl = "".join(f",\n    {c} TEXT NOT NULL" for c in ESCALATION_COLUMNS)
    stmts.append(
        f"""CREATE TABLE IF NOT EXISTS escalations (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL UNIQUE{escalation_ddl},
    body TEXT NOT NULL
)"""
    )
    stmts.append(
        """CREATE TABLE IF NOT EXISTS changelog (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL UNIQUE,
    run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    event_id TEXT NOT NULL,
    material INTEGER NOT NULL,
    body TEXT NOT NULL
)"""
    )
    stmts.append(
        """CREATE TABLE IF NOT EXISTS replay_days (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL UNIQUE,
    run_id TEXT NOT NULL,
    day TEXT NOT NULL,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL
)"""
    )
    stmts += [
        f"CREATE INDEX IF NOT EXISTS {t}_{c} ON {t} ({c})"
        for t in ("directives", "escalations", "changelog")
        for c in ("run_id", "event_id")
    ]
    return stmts


def all_ddl() -> list[str]:
    stmts: list[str] = []
    for spec in OBJECT_SPECS:
        stmts += _object_ddl(spec)
    stmts += _log_ddl()
    for table in ALL_TABLES:
        stmts += _append_only_ddl(table)
    return stmts


class Database:
    """One SQLite file, one connection, one lock. Writes run in ``BEGIN IMMEDIATE`` transactions.

    The connection is shared across threads (concurrent role instances in session 2c), so every
    statement runs under the lock.
    """

    def __init__(self, path: Path, *, readonly: bool = False) -> None:
        """``readonly`` (phase 5b readers: the API while a worker writes): open an existing file
        without running the schema statements, which would take the write lock, and wait up to
        ``READ_TIMEOUT`` seconds for a writer's transaction instead of failing as "locked"."""
        self.path = path
        self._lock = threading.RLock()
        if readonly:
            self.connection = sqlite3.connect(
                f"{path.resolve().as_uri()}?mode=ro",
                uri=True,
                isolation_level=None,
                check_same_thread=False,
                timeout=READ_TIMEOUT,
            )
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        for pragma in CONNECTION_PRAGMAS:
            self.connection.execute(pragma)
        with self.write() as conn:
            for stmt in all_ddl():
                conn.execute(stmt)

    def schema_ready(self) -> bool:
        """True once the store's tables exist. A writer creates the file a moment before it commits
        the schema (all tables in one transaction), so a read-only reader checks this first."""
        rows = self.read(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?",
            (ALL_TABLES[-1],),
        )
        return bool(rows and rows[0][0])

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                yield self.connection
            except BaseException:
                self.connection.execute("ROLLBACK")
                raise
            self.connection.execute("COMMIT")

    def read(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with self._lock:
            return self.connection.execute(sql, params).fetchall()

    def close(self) -> None:
        with self._lock:
            self.connection.close()
