"""The live feed of one run: ``GET /runs/{id}/stream``, Server-Sent Events (phase-5.md §5b).

SSE, not WebSocket (docs/decisions.md "Live feed: SSE"): the feed only goes server -> browser,
and commands are ordinary POSTs. The stream polls the run store (and the run's control file) and
sends, in replay-clock order:

- ``forecast`` (a new forecast version, as ``/forecasts`` returns it), ``changelog``, ``event``,
  ``directive`` (with the orchestrator's reason), ``review`` (verifier gate results),
  ``llm_call`` and ``tool_call`` (summaries only);
- ``status`` when the worker's state changes (after the replay messages of that poll: it is on
  the wall clock);
- ``end`` once the run is over (finished, stopped, failed, lost, or a run nobody steers) and every
  row has been sent; then the stream closes. A comment line every 15 s keeps proxies open.

Every message's ``id`` is a cursor: the last ``rowid`` sent from each table (SQLite dialect: a
later Postgres store needs its own sequence). A client that reconnects with ``Last-Event-ID`` (or
``?cursor=``) gets exactly the messages after it, no gaps, no repeats. The API never creates a run
store: until the worker has made ``store.sqlite`` the stream only reports status.
"""

from __future__ import annotations

import asyncio
import heapq
import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from harness.api.activity import changelog_entry, review_out
from harness.api.control import Controller, RunStatusOut
from harness.api.evidence import directive_out, llm_call_out, tool_call_out
from harness.api.queries import forecast_out
from harness.api.runs import ApiError
from harness.core.models import Event, Forecast, Verification
from harness.store import ChangelogRecord, DirectiveRecord, LLMCallRecord, RunStore, ToolCallRecord
from harness.store.control import FINAL_STATES, ControlStore, Status

# table -> (cursor key, SSE event name, row body -> payload). Order = priority within one time.
Convert = Callable[[str], BaseModel]


def _event(b: str) -> BaseModel:
    return Event.model_validate_json(b)


def _directive(b: str) -> BaseModel:
    return directive_out(DirectiveRecord.model_validate_json(b))


def _tool(b: str) -> BaseModel:
    return tool_call_out(ToolCallRecord.model_validate_json(b))


def _llm(b: str) -> BaseModel:
    return llm_call_out(LLMCallRecord.model_validate_json(b))


def _verification(b: str) -> BaseModel:
    return review_out(Verification.model_validate_json(b))


def _forecast(b: str) -> BaseModel:
    return forecast_out(Forecast.model_validate_json(b))


def _changelog(b: str) -> BaseModel:
    return changelog_entry(ChangelogRecord.model_validate_json(b))


TABLES: tuple[tuple[str, str, str, Convert], ...] = (
    ("events", "e", "event", _event),
    ("directives", "d", "directive", _directive),
    ("tool_calls", "t", "tool_call", _tool),
    ("llm_calls", "l", "llm_call", _llm),
    ("verifications", "v", "review", _verification),
    ("forecasts", "f", "forecast", _forecast),
    ("changelog", "c", "changelog", _changelog),
)
KEYS = tuple(k for _, k, _, _ in TABLES) + ("s",)  # "s": worker status rows
BATCH = 500
KEEPALIVE = 15.0


class Cursor(dict[str, int]):
    def encode(self) -> str:
        return ".".join(f"{k}{self.get(k, 0)}" for k in KEYS)

    @classmethod
    def decode(cls, raw: str | None) -> Cursor:
        cur = cls({k: 0 for k in KEYS})
        if not raw:
            return cur
        try:
            for part in raw.split("."):
                key, num = part[0], int(part[1:])
                if key not in KEYS or num < 0:
                    raise ValueError(part)
                cur[key] = num
        except (ValueError, IndexError):
            raise ApiError(422, f"bad stream cursor {raw!r}") from None
        return cur


@dataclass(frozen=True)
class Message:
    event: str
    data: str
    id: str | None = None

    def render(self) -> str:
        lines = [f"id: {self.id}"] if self.id else []
        lines.append(f"event: {self.event}")
        lines += [f"data: {line}" for line in self.data.splitlines() or [""]]
        return "\n".join(lines) + "\n\n"


def _json(model: BaseModel) -> str:
    return model.model_dump_json(exclude_none=True)


def store_rows(store: RunStore, cursor: Cursor) -> Iterator[tuple[str, int, str, str, str]]:
    """(created_at, priority, key, event name, body) after ``cursor``, merged in time order
    across tables while each table keeps its own row order."""
    streams = []
    for prio, (table, key, name, _) in enumerate(TABLES):
        rows = store.db.read(
            f"SELECT rowid, created_at, body FROM {table} WHERE rowid > ? ORDER BY rowid LIMIT ?",
            (cursor[key], BATCH),
        )
        streams.append([(created, prio, rowid, key, name, body) for rowid, created, body in rows])
    for created, _prio, rowid, key, name, body in heapq.merge(*streams, key=lambda r: (r[0], r[1])):
        yield created, rowid, key, name, body


def replay_messages(store: RunStore, cursor: Cursor) -> list[Message]:
    """New run-store rows as messages; advances ``cursor``."""
    convert = {key: fn for _, key, _, fn in TABLES}
    out = []
    for _, rowid, key, name, body in store_rows(store, cursor):
        cursor[key] = max(cursor[key], rowid)
        out.append(Message(name, _json(convert[key](body)), cursor.encode()))
    return out


def _status_rows(run_dir: Path) -> list[Status]:
    path = run_dir / "control.sqlite"
    if not path.is_file():
        return []
    c = ControlStore(path, readonly=True)
    try:
        return c.statuses()
    finally:
        c.close()


def status_messages(
    rows: list[Status], current: RunStatusOut, cursor: Cursor, last_state: str | None
) -> tuple[list[Message], str | None]:
    """One ``status`` message per state transition in the rows after the cursor (heartbeat rows
    that repeat a state are skipped), so a short state such as "paused" is never missed between
    polls. The last message carries the run's full current status."""
    new = rows[cursor["s"] :]
    out: list[Message] = []
    changes = []
    for row in new:
        if row.state != last_state:
            changes.append(row)
            last_state = row.state
    cursor["s"] = len(rows)
    for i, row in enumerate(changes):
        if i == len(changes) - 1 and row.state == current.state:
            payload = current
        else:
            payload = current.model_copy(
                update={
                    "state": row.state,
                    "clock": row.clock,
                    "steps_done": row.steps_done,
                    "updated_at": row.created_at,
                }
            )
        out.append(Message("status", _json(payload), cursor.encode()))
    return out, last_state


def _over(st: RunStatusOut) -> bool:
    return st.state in FINAL_STATES or st.state in ("lost", "not_controlled")


async def stream(
    controller: Controller,
    run_id: str,
    cursor: Cursor,
    *,
    poll: float = 0.5,
    keepalive: float = KEEPALIVE,
) -> AsyncIterator[str]:
    run_dir = controller.runs_root / run_id
    store: RunStore | None = None
    last_state: str | None = None
    last_beat = time.monotonic()
    try:
        while True:
            st = controller.status(run_id)  # 404 before the stream starts if unknown
            over = _over(st)  # read before the rows, so rows written before "over" are sent
            sent = False
            if store is None and (run_dir / "store.sqlite").is_file():
                opened = RunStore.open(run_dir / "store.sqlite", scenario_id="", readonly=True)
                if opened.db.schema_ready():
                    store = opened
                else:  # the worker has made the file but not committed its tables yet
                    opened.close()
            if store is not None:
                while batch := replay_messages(store, cursor):
                    for m in batch:
                        yield m.render()
                    sent = True
            msgs, last_state = status_messages(_status_rows(run_dir), st, cursor, last_state)
            for m in msgs:
                yield m.render()
                sent = True
            if over:
                yield Message("end", json.dumps({"state": st.state}), cursor.encode()).render()
                return
            if sent:
                last_beat = time.monotonic()
            elif time.monotonic() - last_beat >= keepalive:
                yield ": keep-alive\n\n"
                last_beat = time.monotonic()
            await asyncio.sleep(poll)
    finally:
        if store is not None:
            store.close()


__all__ = ["Cursor", "Message", "replay_messages", "stream"]
