"""Event sources for the replay loop (phase-3.md §3a).

Each source turns one clock step ``(prev, now]`` into ``Event`` objects, reading only through the
``DataSource`` interfaces with ``as_of = now``. Nothing published, scheduled or resolved after
``now`` is ever emitted. Events are stamped ``created_at = now`` (the step time) and
``occurred_at`` = when the thing happened inside the step. Payloads hold JSON-native values only
(ISO-8601 strings for times), so a stored event equals itself after a round trip.

Event ids are deterministic (docs/decisions.md "Event sources and detector"), so two replays of
the same data produce identical stores:

- ``evt_new_source_<doc_id>``
- ``evt_heartbeat_<scheduled time>``
- ``evt_resolution_<contract_id>``
- ``evt_user_edit_<n>`` (position in the edit file, from 1)
- ``evt_market_move_<contract_id>_<step time>`` (see ``harness.runtime.detector``)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harness.core.models import Event, NonBlankStr
from harness.core.scenario_config import ScenarioConfigError, yaml_as_json
from harness.core.timeutils import UtcDatetime, ensure_utc
from harness.data.interfaces import DataSource

ALL_DOCUMENTS = 1_000_000  # TextData.search limit meaning "everything visible"
_KIND_ORDER = {"resolution": 0, "market_move": 1, "new_source": 2, "user_edit": 3, "heartbeat": 4}


def iso(dt: datetime) -> str:
    """UTC time as ``2026-11-02T09:09:00Z`` (second precision; JSON-native)."""
    return ensure_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(dt: datetime) -> str:
    """UTC time for use inside an id: ``20261102T090900Z``."""
    return ensure_utc(dt).strftime("%Y%m%dT%H%M%SZ")


@dataclass(frozen=True)
class DriverRef:
    """A driver contract and its venue of record (the only venue whose price counts)."""

    contract_id: str
    venue: str


class EventSource(Protocol):
    def poll(self, prev: datetime, now: datetime) -> list[Event]:
        """Events for the step ``(prev, now]``, read at ``as_of = now``."""
        ...


def _step(prev: datetime, now: datetime) -> tuple[datetime, datetime]:
    prev, now = ensure_utc(prev), ensure_utc(now)
    if now < prev:
        raise ValueError(f"step end {now.isoformat()} must not be before its start (after)")
    return prev, now


def collect_events(sources: Sequence[EventSource], prev: datetime, now: datetime) -> list[Event]:
    """Every source's events for the step, ordered by (occurred_at, kind, id). Deterministic."""
    prev, now = _step(prev, now)
    events = [e for src in sources for e in src.poll(prev, now)]
    return sorted(events, key=lambda e: (e.occurred_at, _KIND_ORDER[e.kind], e.id))


# ------------------------------------------------------------------ new documents


class NewSourceSource:
    """``new_source`` for each document with ``prev < published_at <= now``."""

    def __init__(self, data: DataSource) -> None:
        self._data = data

    def poll(self, prev: datetime, now: datetime) -> list[Event]:
        prev, now = _step(prev, now)
        docs = self._data.text.search("", as_of=now, limit=ALL_DOCUMENTS)
        fresh = sorted(
            (d for d in docs if d.published_at > prev), key=lambda d: (d.published_at, d.doc_id)
        )
        return [
            Event(
                id=f"evt_new_source_{d.doc_id}",
                created_at=now,
                kind="new_source",
                occurred_at=d.published_at,
                payload={
                    "doc_id": d.doc_id,
                    "published_at": iso(d.published_at),
                    "actor_ids": list(d.actor_ids),
                    "source_type": d.source_type,
                    "title": d.title[:200],
                },
            )
            for d in fresh
        ]


# ------------------------------------------------------------------ heartbeat


class HeartbeatSource:
    """``heartbeat`` at ``start + k * every`` for k >= 1 (never at the start itself)."""

    def __init__(self, *, start: datetime, every: timedelta) -> None:
        if every <= timedelta(0):
            raise ValueError("heartbeat interval must be positive")
        self._start = ensure_utc(start)
        self._every = every

    def poll(self, prev: datetime, now: datetime) -> list[Event]:
        prev, now = _step(prev, now)
        out = []
        k = max(1, (prev - self._start) // self._every + 1)
        while (at := self._start + k * self._every) <= now:
            if at > prev:
                out.append(
                    Event(
                        id=f"evt_heartbeat_{stamp(at)}",
                        created_at=now,
                        kind="heartbeat",
                        occurred_at=at,
                        payload={"scheduled_at": iso(at)},
                    )
                )
            k += 1
        return out


# ------------------------------------------------------------------ resolution


class ResolutionSource:
    """``resolution`` once a driver's venue of record publishes its result (other venues are
    ignored; docs/decisions.md "Event sources and detector")."""

    def __init__(self, data: DataSource, drivers: Sequence[DriverRef]) -> None:
        self._data = data
        self._drivers = list(drivers)

    def poll(self, prev: datetime, now: datetime) -> list[Event]:
        prev, now = _step(prev, now)
        seen = {(c.contract_id, c.venue): c for c in self._data.markets.list_contracts(as_of=now)}
        out = []
        for d in self._drivers:
            c = seen.get((d.contract_id, d.venue))
            if c is None or c.resolved_at is None or c.resolution is None:
                continue
            if prev < c.resolved_at <= now:
                out.append(
                    Event(
                        id=f"evt_resolution_{d.contract_id}",
                        created_at=now,
                        kind="resolution",
                        occurred_at=now,
                        payload={
                            "contract_id": d.contract_id,
                            "venue": d.venue,
                            "value": c.resolution,
                            "resolved_at": iso(c.resolved_at),
                        },
                    )
                )
        return out


# ------------------------------------------------------------------ user edits


class UserEditError(ValueError):
    """A user-edit script that cannot be read or does not validate. The message names the file."""


class _Edit(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    description: NonBlankStr
    changes: dict[str, Any] = Field(default_factory=dict)  # meaning defined in session 3c


class _EditEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    at: UtcDatetime
    edit: _Edit


class _EditFile(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)

    entries: list[_EditEntry]


class UserEditSource:
    """``user_edit`` events from a script: a YAML list of ``{at, edit: {description, changes}}``.

    ``at`` must be a quoted ISO-8601 time with a time zone. ``changes`` is free-form in 3a.
    """

    def __init__(self, entries: Sequence[tuple[datetime, dict[str, Any]]]) -> None:
        self._entries = [(ensure_utc(at), dict(edit)) for at, edit in entries]

    @classmethod
    def from_file(cls, path: Path) -> UserEditSource:
        try:
            text = yaml_as_json(path.read_bytes())
            if not text.lstrip().startswith("["):
                raise UserEditError("the file must be a list of edits")
            parsed = _EditFile.model_validate_json(f'{{"entries": {text}}}')
        except ScenarioConfigError as exc:
            raise UserEditError(f"{path}: {exc}") from None
        except UserEditError as exc:
            raise UserEditError(f"{path}: {exc}") from None
        except ValidationError as exc:
            msg = str(exc)
            if "timezone" in msg.lower() or "naive" in msg.lower():
                msg = f"every `at` needs a time zone: {msg}"
            raise UserEditError(f"{path}: {msg}") from None
        return cls([(e.at, e.edit.model_dump()) for e in parsed.entries])

    def poll(self, prev: datetime, now: datetime) -> list[Event]:
        prev, now = _step(prev, now)
        return [
            Event(
                id=f"evt_user_edit_{n:03d}",
                created_at=now,
                kind="user_edit",
                occurred_at=at,
                payload={**edit, "at": iso(at)},
            )
            for n, (at, edit) in enumerate(self._entries, start=1)
            if prev < at <= now
        ]
