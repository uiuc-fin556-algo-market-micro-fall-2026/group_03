"""Run store: one SQLite file per run holding the versioned core objects and the call logs.

See ``docs/phases/phase-2.md`` §2a. The caller chooses the path (``runs/<run_id>/store.sqlite``).
"""

from __future__ import annotations

from pathlib import Path
from types import TracebackType
from typing import Self

from harness.store.logs import (
    CallLog,
    ChangelogRecord,
    DirectiveRecord,
    EscalationRecord,
    LLMCallRecord,
    ReplayDayRecord,
    RouteRecord,
    RunRecord,
    TargetChange,
    ToolCallRecord,
)
from harness.store.objects import ObjectStore, StoreError, StoreView, VersionConflictError
from harness.store.schema import Database

__all__ = [
    "CallLog",
    "ChangelogRecord",
    "TargetChange",
    "DirectiveRecord",
    "EscalationRecord",
    "LLMCallRecord",
    "ReplayDayRecord",
    "RouteRecord",
    "RunRecord",
    "ToolCallRecord",
    "ObjectStore",
    "RunStore",
    "StoreError",
    "StoreView",
    "VersionConflictError",
]


class RunStore:
    """Everything one run stores in one file: core objects (``objects``), call logs (``logs``)."""

    def __init__(self, db: Database, scenario_id: str) -> None:
        self.db = db
        self.objects = ObjectStore(db, scenario_id)
        self.logs = CallLog(db)

    @classmethod
    def open(cls, path: Path, *, scenario_id: str, readonly: bool = False) -> RunStore:
        """Open (creating if needed) the store file at ``path``; ``readonly`` opens an existing
        file for reading only, never taking the write lock (see ``Database``)."""
        return cls(Database(path, readonly=readonly), scenario_id)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
