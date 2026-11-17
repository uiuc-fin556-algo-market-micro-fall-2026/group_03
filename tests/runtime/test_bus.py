"""Event bus (phase-3.md §3b): store first, route, then handle one event at a time.

Tests drive the bus with ``asyncio.run`` (no async test plugin needed).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from runtime_samples import StubData, beat, doc, markets_for_world, move, world

from harness.core.models import Event, TriggerRules
from harness.runtime.bus import EventBus
from harness.runtime.router import RoutedEvent, Router
from harness.store import RunStore, StoreError

RUN = "run_bus"
RULES = TriggerRules()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "store.sqlite", scenario_id="scn_test")
    world(s)
    try:
        yield s
    finally:
        s.close()


class Recorder:
    """A handler that records what it saw, and yields to the loop mid-way like real work."""

    def __init__(self, store: RunStore) -> None:
        self.store = store
        self.seen: list[RoutedEvent] = []
        self.trace: list[tuple[str, str]] = []
        self.active = 0
        self.max_active = 0

    async def __call__(self, routed: RoutedEvent) -> None:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.trace.append(("start", routed.event.id))
        assert self.store.objects.get(routed.event.id) == routed.event  # stored before handling
        assert self.store.logs.routes(event_id=routed.event.id)[-1].status == "handled"
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.seen.append(routed)
        self.trace.append(("end", routed.event.id))
        self.active -= 1


def make_bus(store: RunStore, handler: Recorder) -> EventBus:
    r = Router(store, StubData(markets_for_world()), run_id=RUN, rules=RULES)  # type: ignore[arg-type]
    return EventBus(store, r, handler)


def events() -> list[Event]:
    return [
        move("C", 10, 0.40, 0.46),
        doc("doc_1", 10.2, ["alice"]),
        move("C", 11, 0.42, 0.48),  # merged into the first move
        doc("doc_1", 10.5, ["alice"], event_id="evt_new_source_doc_1_b"),  # dropped
        beat(12),
    ]


def test_every_event_is_stored_and_routed_but_only_handled_ones_reach_the_handler(
    store: RunStore,
) -> None:
    h = Recorder(store)
    bus = make_bus(store, h)
    evs = events()
    bus.publish(evs)
    for e in evs:  # stored at publish time, before any handling
        assert store.objects.get(e.id) == e
    out = asyncio.run(bus.drain())
    assert [x.event.id for x in out] == [e.id for e in evs]  # FIFO
    assert [x.status for x in out] == ["handled", "handled", "merged", "dropped", "handled"]
    assert [x.event.id for x in h.seen] == [evs[0].id, evs[1].id, evs[4].id]
    assert [r.event_id for r in store.logs.routes(run_id=RUN)] == [e.id for e in evs]


def test_one_event_runs_to_completion_before_the_next_starts(store: RunStore) -> None:
    h = Recorder(store)
    bus = make_bus(store, h)
    bus.publish(events())

    async def two_drains() -> None:
        await asyncio.gather(bus.drain(), bus.drain())

    asyncio.run(two_drains())
    assert h.max_active == 1
    starts_and_ends = [kind for kind, _ in h.trace]
    assert starts_and_ends == ["start", "end"] * 3
    assert len(h.seen) == 3  # each event handled once, even with two drains racing


def test_publishing_the_same_event_again_is_safe(store: RunStore) -> None:
    """A resume can re-poll a step: the event is not stored twice and is dropped by the router."""
    h = Recorder(store)
    bus = make_bus(store, h)
    e = move("C", 10, 0.40, 0.46)
    bus.publish([e])
    asyncio.run(bus.drain())
    bus.publish([e])
    [again] = asyncio.run(bus.drain())
    assert again.status == "dropped" and len(h.seen) == 1
    assert store.objects.history(e.id) == [e]


def test_a_different_event_under_a_stored_id_is_an_error(store: RunStore) -> None:
    bus = make_bus(store, Recorder(store))
    e = move("C", 10, 0.40, 0.46)
    bus.publish([e])
    clash = e.model_copy(update={"payload": {**e.payload, "p_after": 0.9}})
    with pytest.raises(StoreError, match=e.id):
        bus.publish([clash])


def test_events_published_while_handling_wait_their_turn(store: RunStore) -> None:
    later = beat(12)

    class Publisher(Recorder):
        async def __call__(self, routed: RoutedEvent) -> None:
            if routed.event.kind == "market_move":
                bus.publish([later])
            await super().__call__(routed)

    h = Publisher(store)
    bus = make_bus(store, h)
    bus.publish([move("C", 10, 0.40, 0.46), doc("doc_1", 10.2, ["alice"])])
    asyncio.run(bus.drain())
    assert [x.event.id for x in h.seen] == [
        "evt_market_move_C_20261102T100000Z",
        "evt_new_source_doc_1",
        later.id,
    ]
    assert h.max_active == 1


def test_a_failing_handler_stops_the_drain_and_keeps_the_rest_queued(store: RunStore) -> None:
    class Boom(Recorder):
        async def __call__(self, routed: RoutedEvent) -> None:
            if routed.event.kind == "new_source":
                raise RuntimeError("handler failed")
            await super().__call__(routed)

    h = Boom(store)
    bus = make_bus(store, h)
    bus.publish([move("C", 10, 0.40, 0.46), doc("doc_1", 10.2, ["alice"]), beat(12)])
    with pytest.raises(RuntimeError, match="handler failed"):
        asyncio.run(bus.drain())
    assert bus.pending == 1  # the heartbeat is still queued
    assert [x.event.kind for x in h.seen] == ["market_move"]


def test_drain_on_an_empty_bus_returns_nothing(store: RunStore) -> None:
    assert asyncio.run(make_bus(store, Recorder(store)).drain()) == []
