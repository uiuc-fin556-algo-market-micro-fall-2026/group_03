"""Append-only call logs of a run: tool calls, LLM calls, and the run record itself.

Tables (phase-2.md §2a):

- ``tool_calls``: role, tool, args, result summary, as_of, latency, ok/error
- ``llm_calls``: role, backend, tokens in/out, latency, error
- ``runs``: run_id, scenario, dataset manifest, git commit, config hash
- ``event_routes``: what the event router decided for each event (phase-3.md §3b)
- ``directives``: every orchestrator directive, executed or rejected (phase-3.md §3c)
- ``escalations``: items for human review (phase-3.md §3c; shown in phase 5)
- ``changelog``: one entry per event that wrote forecast versions (phase-3.md §3d)
- ``replay_days``: one row per simulated day of a replay, written at its checkpoint (3e)

Each record also carries ``run_id`` and ``created_at`` (from the run's clock). Prompts and
replies are not stored here. The store records what it is given; computing the git commit or
config hash is the caller's job.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, ClassVar, Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from harness.core.models import NonBlankStr
from harness.core.timeutils import UtcDatetime
from harness.store.objects import StoreError
from harness.store.schema import (
    CHANGELOG_COLUMNS,
    DIRECTIVE_COLUMNS,
    ESCALATION_COLUMNS,
    LOG_COLUMNS,
    ROUTE_COLUMNS,
    Database,
    ts,
)

NonNegInt = Annotated[int, Field(ge=0)]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)


class _CallRecord(_Record):
    ID_PREFIX: ClassVar[str] = ""

    id: str
    run_id: NonBlankStr
    role: NonBlankStr
    latency_ms: float = Field(ge=0.0)
    ok: bool
    error: str | None = None
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _check_id_and_error(self) -> Self:
        if not self.id.startswith(self.ID_PREFIX):
            raise ValueError(f"id must start with {self.ID_PREFIX!r}")
        if self.ok and self.error is not None:
            raise ValueError("error must be empty when ok is true")
        if not self.ok and not (self.error and self.error.strip()):
            raise ValueError("error is required when ok is false")
        return self


class ToolCallRecord(_CallRecord):
    """One tool call made by a role."""

    ID_PREFIX: ClassVar[str] = "tcl_"

    # ASSUMPTION: log rows get random ids; they are records, not versioned core objects.
    id: str = Field(default_factory=lambda: f"tcl_{uuid4().hex}")

    agent_id: NonBlankStr | None = None  # the role instance, e.g. "impact_analyst#2"
    tool: NonBlankStr
    args: dict[str, Any] = Field(default_factory=dict)
    result_summary: str
    as_of: UtcDatetime  # the as_of the tool ran with
    as_of_requested: UtcDatetime | None = None  # set when the agent asked for a later one (clipped)
    # The result exactly as the model saw it (after truncation); None for a failed call.
    result: dict[str, Any] | None = None
    truncated: bool = False


class LLMCallRecord(_CallRecord):
    """One LLM call made for a role. Token counts are ``None`` when the backend reports none."""

    ID_PREFIX: ClassVar[str] = "llc_"

    id: str = Field(default_factory=lambda: f"llc_{uuid4().hex}")

    agent_id: NonBlankStr | None = None  # the role instance, e.g. "impact_analyst#2"
    backend: NonBlankStr
    model: str | None = None
    tokens_in: NonNegInt | None = None
    tokens_out: NonNegInt | None = None
    attempts: Annotated[int, Field(ge=1)] | None = None  # backend tries (CLI retries a bad reply)
    # phase 4e: the event being handled when the call was made (None outside an event, e.g. the
    # replay's opening research pass or a static run). In the body only, not a column.
    event_id: str | None = None


class RunRecord(_Record):
    """What a run ran on: scenario, dataset manifest, code version and config hash."""

    run_id: NonBlankStr
    scenario_id: NonBlankStr
    dataset_manifest: dict[str, Any]
    git_commit: str | None = None  # None when the run is not inside a git checkout
    config_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]  # sha256 hex
    created_at: UtcDatetime


RouteStatus = Literal["handled", "merged", "dropped"]


class RouteRecord(_Record):
    """What the router decided for one event.

    ``handled``: passed on to the handler. ``merged``: folded into the earlier event
    ``merged_into`` (debounce). ``dropped``: not passed on (``reason`` says why, e.g. a duplicate).
    ``tags`` and ``context`` are the router's classification and attached context, JSON-native.
    Rows have no id: ``seq`` orders them, so two replays of the same data log identical rows.
    """

    run_id: NonBlankStr
    event_id: Annotated[str, Field(pattern=r"^evt_\S+$")]
    kind: NonBlankStr
    status: RouteStatus
    merged_into: str | None = None
    reason: str | None = None
    tags: list[str] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _status_fields(self) -> Self:
        if (self.status == "merged") != (self.merged_into is not None):
            raise ValueError("merged_into is required when status is 'merged', and only then")
        if self.status != "handled" and not (self.reason and self.reason.strip()):
            raise ValueError(f"reason is required when status is {self.status!r}")
        return self


DirectiveStatus = Literal["executed", "rejected"]
DirectiveSource = Literal["rule", "llm", "rule_fallback", "setup", "verifier", "user"]
EventId = Annotated[str, Field(pattern=r"^evt_\S+$")]


class DirectiveRecord(_Record):
    """One directive an orchestrator issued for an event, and what the executor did with it.

    ``round`` is the orchestration round inside the event (from 1), ``index`` the directive's
    position in that round's output. ``directive`` is the directive as JSON. A rejected directive
    has its reasons in ``errors``; an executed one may carry a ``result`` summary. ``source`` says
    who issued it: the rule orchestrator, the LLM orchestrator, the rule orchestrator as the LLM's
    fallback, or the runtime adopting setup-pass instances. Rows have no id (``seq`` orders them).
    """

    run_id: NonBlankStr
    event_id: EventId
    round: Annotated[int, Field(ge=1)]
    index: Annotated[int, Field(ge=0)]
    kind: NonBlankStr
    status: DirectiveStatus
    instance_id: str | None = None
    directive: dict[str, Any]
    errors: list[str] = Field(default_factory=list)
    result: dict[str, Any] = Field(default_factory=dict)
    source: DirectiveSource
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _errors_match_status(self) -> Self:
        if (self.status == "rejected") != bool(self.errors):
            raise ValueError("errors are required when status is 'rejected', and only then")
        return self


class EscalationRecord(_Record):
    """An item for human review. Nothing blocks on it in replay; phase 5 shows the queue."""

    id: Annotated[str, Field(pattern=r"^esc_\S+$")]
    run_id: NonBlankStr
    event_id: EventId
    reason: NonBlankStr
    links: list[str] = Field(default_factory=list)
    status: Literal["open"] = "open"
    created_at: UtcDatetime


class TargetChange(_Record):
    """One target's new forecast version within a changelog entry."""

    target_id: NonBlankStr
    forecast_id: NonBlankStr
    from_version: Annotated[int, Field(ge=1)] | None
    to_version: Annotated[int, Field(ge=1)]
    kind: Literal["initial", "material", "minor"]
    reasons: list[str] = Field(default_factory=list)
    old: dict[str, Any] | None = None  # status and numbers of the previous version
    new: dict[str, Any]


class ChangelogRecord(_Record):
    """What changed in the forecasts after one event, and why.

    ``what_changed`` is always written by code (every number); ``why`` is written by the reporter
    for a material change caused by research, else by code (``written_by``). ``links`` point to
    the event, the executed directives (``"<round>.<index>"``), the new input estimates, their
    claims and the forecast versions. Entries are never revised, so they carry no version.
    """

    id: Annotated[str, Field(pattern=r"^chg_\S+$")]
    run_id: NonBlankStr
    scenario_id: NonBlankStr
    event_id: EventId
    trigger: dict[str, Any]
    changes: list[TargetChange] = Field(min_length=1)
    unchanged: list[str] = Field(default_factory=list)  # targets re-aggregated with no change
    material: bool
    what_changed: NonBlankStr
    why: NonBlankStr
    written_by: NonBlankStr
    links: dict[str, list[str]] = Field(default_factory=dict)
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _material_matches(self) -> Self:
        if self.material != any(c.kind == "material" for c in self.changes):
            raise ValueError("material must be true exactly when a change is material")
        return self


class ReplayDayRecord(_Record):
    """One simulated day of a replay, written when the day's checkpoint is taken."""

    run_id: NonBlankStr
    day: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]  # UTC date
    clock_time: UtcDatetime  # the replay clock at the checkpoint
    events_seen: NonNegInt
    events_handled: NonNegInt
    llm_calls: NonNegInt
    tokens: NonNegInt
    degraded_at: UtcDatetime | None = None  # when the day's LLM budget ran out
    checkpoint: str | None = None  # the checkpoint file, relative to the run folder
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _handled_within_seen(self) -> Self:
        if self.events_handled > self.events_seen:
            raise ValueError("events_handled must not exceed events_seen")
        return self


class CallLog:
    """Write and read the call logs of one store file. Append-only: no update, no delete."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def _append(self, table: str, rec: _CallRecord) -> None:
        cols = LOG_COLUMNS[table]
        dumped = rec.model_dump()
        values = [
            ts(dumped[c]) if c == "created_at" else int(dumped[c]) if c == "ok" else dumped[c]
            for c in cols
        ]
        names = ", ".join(("id", "seq", *cols, "body"))
        marks = ", ".join("?" for _ in range(len(cols) + 3))
        with self._db.write() as conn:
            seq = conn.execute(f"SELECT COALESCE(MAX(seq), 0) + 1 FROM {table}").fetchone()[0]
            try:
                conn.execute(
                    f"INSERT INTO {table} ({names}) VALUES ({marks})",
                    (rec.id, seq, *values, rec.model_dump_json()),
                )
            except sqlite3.IntegrityError:
                raise StoreError(f"{table}: id {rec.id} already logged") from None

    def _read(self, table: str, filters: dict[str, Any]) -> list[str]:
        where, params = ["1 = 1"], []
        for name, value in sorted(filters.items()):
            if value is not None:
                where.append(f"{name} = ?")
                params.append(int(value) if isinstance(value, bool) else value)
        sql = f"SELECT body FROM {table} WHERE {' AND '.join(where)} ORDER BY seq"
        return [row[0] for row in self._db.read(sql, tuple(params))]

    def log_tool_call(self, rec: ToolCallRecord) -> None:
        self._append("tool_calls", rec)

    def log_llm_call(self, rec: LLMCallRecord) -> None:
        self._append("llm_calls", rec)

    def tool_calls(
        self,
        *,
        run_id: str | None = None,
        role: str | None = None,
        agent_id: str | None = None,
        tool: str | None = None,
        ok: bool | None = None,
    ) -> list[ToolCallRecord]:
        """Logged tool calls matching every given filter, in insertion order."""
        filters = {"run_id": run_id, "role": role, "agent_id": agent_id, "tool": tool, "ok": ok}
        return [ToolCallRecord.model_validate_json(b) for b in self._read("tool_calls", filters)]

    def llm_calls(
        self,
        *,
        run_id: str | None = None,
        role: str | None = None,
        agent_id: str | None = None,
        ok: bool | None = None,
    ) -> list[LLMCallRecord]:
        """Logged LLM calls matching every given filter, in insertion order."""
        filters = {"run_id": run_id, "role": role, "agent_id": agent_id, "ok": ok}
        return [LLMCallRecord.model_validate_json(b) for b in self._read("llm_calls", filters)]

    def _append_seq(
        self, table: str, cols: tuple[str, ...], rec: _Record, row_id: str | None = None
    ) -> None:
        """Append to a ``seq``-ordered table; ``row_id`` for tables with an ``id`` key."""
        dumped = rec.model_dump()
        values = [ts(dumped[c]) if c == "created_at" else dumped[c] for c in cols]
        keys = ("id", "seq") if row_id is not None else ("seq",)
        names = ", ".join((*keys, *cols, "body"))
        marks = ", ".join("?" for _ in range(len(keys) + len(cols) + 1))
        with self._db.write() as conn:
            seq = conn.execute(f"SELECT COALESCE(MAX(seq), 0) + 1 FROM {table}").fetchone()[0]
            head = (row_id, seq) if row_id is not None else (seq,)
            try:
                conn.execute(
                    f"INSERT INTO {table} ({names}) VALUES ({marks})",
                    (*head, *values, rec.model_dump_json()),
                )
            except sqlite3.IntegrityError:
                raise StoreError(f"{table}: id {row_id} already logged") from None

    def log_route(self, rec: RouteRecord) -> None:
        self._append_seq("event_routes", ROUTE_COLUMNS, rec)

    def log_directive(self, rec: DirectiveRecord) -> None:
        self._append_seq("directives", DIRECTIVE_COLUMNS, rec)

    def directives(
        self,
        *,
        run_id: str | None = None,
        event_id: str | None = None,
        kind: str | None = None,
        status: DirectiveStatus | None = None,
        instance_id: str | None = None,
    ) -> list[DirectiveRecord]:
        """Logged directives matching every given filter, in insertion order."""
        filters = {
            "run_id": run_id,
            "event_id": event_id,
            "kind": kind,
            "status": status,
            "instance_id": instance_id,
        }
        return [DirectiveRecord.model_validate_json(b) for b in self._read("directives", filters)]

    def log_escalation(self, rec: EscalationRecord) -> None:
        """Write an escalation. Ids are unique; a second one with the same id raises."""
        self._append_seq("escalations", ESCALATION_COLUMNS, rec, row_id=rec.id)

    def log_changelog(self, rec: ChangelogRecord) -> None:
        """Write a changelog entry. Ids are unique; a second one with the same id raises."""
        dumped = rec.model_dump()
        values = [
            ts(dumped[c]) if c == "created_at" else int(dumped[c]) if c == "material" else dumped[c]
            for c in CHANGELOG_COLUMNS
        ]
        names = ", ".join(("id", "seq", *CHANGELOG_COLUMNS, "body"))
        marks = ", ".join("?" for _ in range(len(CHANGELOG_COLUMNS) + 3))
        with self._db.write() as conn:
            seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM changelog").fetchone()[0]
            try:
                conn.execute(
                    f"INSERT INTO changelog ({names}) VALUES ({marks})",
                    (rec.id, seq, *values, rec.model_dump_json()),
                )
            except sqlite3.IntegrityError:
                raise StoreError(f"changelog: id {rec.id} already logged") from None

    def changelog(
        self,
        *,
        run_id: str | None = None,
        event_id: str | None = None,
        material: bool | None = None,
    ) -> list[ChangelogRecord]:
        filters = {"run_id": run_id, "event_id": event_id, "material": material}
        return [ChangelogRecord.model_validate_json(b) for b in self._read("changelog", filters)]

    def log_replay_day(self, rec: ReplayDayRecord) -> None:
        row_id = f"{rec.run_id}:{rec.day}"
        with self._db.write() as conn:
            seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM replay_days").fetchone()[0]
            try:
                conn.execute(
                    "INSERT INTO replay_days (id, seq, run_id, day, created_at, body) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (row_id, seq, rec.run_id, rec.day, ts(rec.created_at), rec.model_dump_json()),
                )
            except sqlite3.IntegrityError:
                raise StoreError(f"replay_days: id {row_id} already logged") from None

    def replay_days(self, *, run_id: str | None = None) -> list[ReplayDayRecord]:
        return [
            ReplayDayRecord.model_validate_json(b)
            for b in self._read("replay_days", {"run_id": run_id})
        ]

    def escalations(
        self, *, run_id: str | None = None, event_id: str | None = None
    ) -> list[EscalationRecord]:
        filters = {"run_id": run_id, "event_id": event_id}
        return [EscalationRecord.model_validate_json(b) for b in self._read("escalations", filters)]

    def routes(
        self,
        *,
        run_id: str | None = None,
        event_id: str | None = None,
        kind: str | None = None,
        status: RouteStatus | None = None,
    ) -> list[RouteRecord]:
        """Logged routing decisions matching every given filter, in insertion order."""
        filters = {"run_id": run_id, "event_id": event_id, "kind": kind, "status": status}
        return [RouteRecord.model_validate_json(b) for b in self._read("event_routes", filters)]

    def record_run(self, rec: RunRecord) -> None:
        """Write the run record. A run is recorded once; a second record for it raises."""
        with self._db.write() as conn:
            try:
                conn.execute(
                    "INSERT INTO runs (run_id, scenario_id, created_at, body) VALUES (?, ?, ?, ?)",
                    (rec.run_id, rec.scenario_id, ts(rec.created_at), rec.model_dump_json()),
                )
            except sqlite3.IntegrityError:
                raise StoreError(f"run {rec.run_id} already recorded") from None

    def run(self, run_id: str) -> RunRecord | None:
        rows = self._db.read("SELECT body FROM runs WHERE run_id = ?", (run_id,))
        return RunRecord.model_validate_json(rows[0][0]) if rows else None
