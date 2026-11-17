"""In-process event bus (phase-3.md §3b).

``publish`` stores every event in the object store **before** it is queued, so nothing is
handled that is not on record. ``drain`` takes events in FIFO order, routes each one
(``Router.route`` logs the decision) and awaits the handler for handled events. One event runs to
completion before the next starts, even when several ``drain`` calls race (a lock serialises
them); parallelism belongs inside an event, across roles. Events a handler publishes while it
runs are queued behind the current one.

Publishing an event that is already stored (a resume re-polling a step) does not store it again;
the router then drops it as already routed. A *different* event under a stored id is an error.
If a handler raises, the drain stops and the remaining events stay queued.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Protocol

from harness.core.models import Event
from harness.runtime.router import RoutedEvent, Router
from harness.store import RunStore, StoreError


class EventHandler(Protocol):
    async def __call__(self, routed: RoutedEvent) -> None:
        """Handle one routed event (status ``handled``). Wired to the orchestrator in 3c."""
        ...


class EventBus:
    def __init__(self, store: RunStore, router: Router, handler: EventHandler) -> None:
        self._store = store
        self._router = router
        self._handler = handler
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._lock: asyncio.Lock | None = None  # one per event loop (each asyncio.run is new)
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    @property
    def pending(self) -> int:
        """Events published but not yet routed."""
        return self._queue.qsize()

    def publish(self, events: Iterable[Event]) -> None:
        """Store each event (unless already stored, identical), then queue it."""
        for event in events:
            stored = self._store.objects.get(event.id)
            if stored is None:
                self._store.objects.put(event)
            elif stored != event:
                raise StoreError(f"{event.id}: a different event with this id is already stored")
            self._queue.put_nowait(event)

    async def drain(self) -> list[RoutedEvent]:
        """Route and handle queued events one at a time until the queue is empty."""
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        out: list[RoutedEvent] = []
        async with self._lock:
            while not self._queue.empty():
                event = self._queue.get_nowait()
                routed = self._router.route(event)
                out.append(routed)
                if routed.status == "handled":
                    await self._handler(routed)
        return out
