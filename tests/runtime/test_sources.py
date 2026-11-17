"""Event sources (phase-3.md §3a): new documents, heartbeats, resolutions, user edits."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harness.core.models import Event
from harness.data.filestore import FileStoreAdapter
from harness.runtime.sources import (
    DriverRef,
    HeartbeatSource,
    NewSourceSource,
    ResolutionSource,
    UserEditError,
    UserEditSource,
    collect_events,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_dataset"
DATA = FileStoreAdapter(FIXTURE)
START = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
H = timedelta(hours=1)


def t(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


def json_native(e: Event) -> bool:
    return json.loads(json.dumps(e.payload)) == e.payload


# ------------------------------------------------------------------ new_source


def test_new_source_emits_documents_published_in_the_step() -> None:
    src = NewSourceSource(DATA)
    events = src.poll(t(2, 9), t(2, 10))
    assert [e.payload["doc_id"] for e in events] == ["doc_0001", "doc_0002"]
    e = events[0]
    assert e.kind == "new_source" and e.id == "evt_new_source_doc_0001"
    assert e.occurred_at == t(2, 9, 9) and e.created_at == t(2, 10)
    assert e.payload["published_at"] == "2026-11-02T09:09:00Z"
    assert set(e.payload) == {"doc_id", "published_at", "actor_ids", "source_type", "title"}
    assert json_native(e)


def test_new_source_carries_actor_ids() -> None:
    [e] = NewSourceSource(DATA).poll(t(2, 20), t(2, 21))
    assert e.payload["doc_id"] == "doc_0004" and e.payload["actor_ids"] == ["ACT_SENATE_R"]


def test_new_source_step_is_half_open_and_never_future() -> None:
    src = NewSourceSource(DATA)
    assert [e.payload["doc_id"] for e in src.poll(t(2, 9, 9), t(2, 10))] == ["doc_0002"]
    assert src.poll(t(3, 12), t(3, 12, 20)) == []  # doc_0008 is at 12:21
    assert [e.payload["doc_id"] for e in src.poll(t(3, 12), t(3, 12, 21))] == ["doc_0008"]


def test_every_document_is_emitted_exactly_once_over_a_stepped_walk() -> None:
    src = NewSourceSource(DATA)
    seen: list[str] = []
    now = START
    while now < t(5, 0):
        seen += [e.payload["doc_id"] for e in src.poll(now, now + H)]
        now += H
    assert seen == [f"doc_{i:04d}" for i in range(1, 13)]


# ------------------------------------------------------------------ heartbeat


def test_heartbeat_on_schedule() -> None:
    src = HeartbeatSource(start=START, every=timedelta(hours=6))
    assert src.poll(START, t(2, 5)) == []
    [e] = src.poll(t(2, 5), t(2, 6))
    assert e.kind == "heartbeat" and e.occurred_at == t(2, 6)
    assert e.id == "evt_heartbeat_20261102T060000Z" and e.payload == {
        "scheduled_at": "2026-11-02T06:00:00Z"
    }
    assert [x.occurred_at for x in src.poll(t(2, 6), t(3, 0))] == [t(2, 12), t(2, 18), t(3, 0)]


def test_heartbeat_never_at_or_before_start() -> None:
    assert HeartbeatSource(start=START, every=H).poll(START - H, START) == []


def test_heartbeat_rejects_bad_settings() -> None:
    with pytest.raises(ValueError):
        HeartbeatSource(start=START, every=timedelta(0))
    with pytest.raises(ValueError):
        HeartbeatSource(start=datetime(2026, 11, 2), every=H)


# ------------------------------------------------------------------ resolution


DRIVERS = [
    DriverRef("HOUSE_D", "VENUE_A"),
    DriverRef("SENATE_D", "VENUE_A"),
    DriverRef("GOV_XX", "VENUE_A"),
]


def test_resolution_when_the_venue_of_record_publishes_it() -> None:
    src = ResolutionSource(DATA, DRIVERS)
    assert src.poll(t(4, 5), t(4, 5, 59)) == []  # not public yet (06:00 on VENUE_A)
    events = src.poll(t(4, 5), t(4, 6))
    assert [e.payload["contract_id"] for e in events] == ["HOUSE_D", "SENATE_D"]
    e = events[0]
    assert e.kind == "resolution" and e.id == "evt_resolution_HOUSE_D"
    assert e.payload == {
        "contract_id": "HOUSE_D",
        "venue": "VENUE_A",
        "value": "no",
        "resolved_at": "2026-11-04T06:00:00Z",
    }
    assert e.occurred_at == t(4, 6)


def test_resolution_is_emitted_once_and_other_venues_are_ignored() -> None:
    src = ResolutionSource(DATA, DRIVERS)
    assert src.poll(t(4, 6), t(4, 8)) == []  # VENUE_B publishes at 07:30: ignored
    assert len(src.poll(START, t(5, 0))) == 2  # GOV_XX never resolves in the fixture


def test_resolution_on_venue_b_as_record() -> None:
    src = ResolutionSource(DATA, [DriverRef("HOUSE_D", "VENUE_B")])
    [e] = src.poll(t(4, 7), t(4, 8))
    assert e.payload["venue"] == "VENUE_B" and e.payload["resolved_at"] == "2026-11-04T07:30:00Z"


# ------------------------------------------------------------------ user edits


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "edits.yaml"
    p.write_text(text)
    return p


EDITS = """\
- at: "2026-11-03T08:00:00Z"
  edit:
    description: add a target
    changes: {add_targets: [SYN_WEAK]}
- at: "2026-11-02T12:30:00Z"
  edit:
    description: tighten the trigger
"""


def test_user_edits_load_and_fire_in_their_step(tmp_path: Path) -> None:
    src = UserEditSource.from_file(write(tmp_path, EDITS))
    [first] = src.poll(t(2, 12), t(2, 13))
    assert first.kind == "user_edit" and first.id == "evt_user_edit_002"
    assert first.occurred_at == t(2, 12, 30)
    assert first.payload == {
        "description": "tighten the trigger",
        "changes": {},
        "at": "2026-11-02T12:30:00Z",
    }
    [second] = src.poll(t(3, 7), t(3, 8))
    assert second.payload["changes"] == {"add_targets": ["SYN_WEAK"]}
    assert src.poll(t(3, 8), t(5, 0)) == []


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ('- at: "2026-11-03T08:00:00"\n  edit: {description: x}\n', "time zone"),
        ("- at: 2026-11-03T08:00:00Z\n  edit: {description: x}\n", "quote"),
        ('- at: "2026-11-03T08:00:00Z"\n  edit: {description: " "}\n', "description"),
        ('- at: "2026-11-03T08:00:00Z"\n  edit: {description: x, surprise: 1}\n', "surprise"),
        ("at: x\n", "list"),
    ],
)
def test_bad_user_edit_files_are_rejected(tmp_path: Path, text: str, match: str) -> None:
    with pytest.raises(UserEditError, match=match):
        UserEditSource.from_file(write(tmp_path, text))


def test_empty_edit_file_means_no_edits(tmp_path: Path) -> None:
    assert UserEditSource.from_file(write(tmp_path, "[]\n")).poll(START, t(9, 0)) == []


# ------------------------------------------------------------------ collecting


def test_collect_events_orders_by_time_kind_and_id(tmp_path: Path) -> None:
    sources = [
        NewSourceSource(DATA),
        HeartbeatSource(start=START, every=timedelta(hours=12)),
        UserEditSource.from_file(write(tmp_path, EDITS)),
    ]
    events = collect_events(sources, START, t(3, 0))
    keys = [(e.occurred_at, e.kind, e.id) for e in events]
    assert keys == sorted(keys)
    assert [e.kind for e in events].count("heartbeat") == 2
    again = collect_events(sources, START, t(3, 0))
    assert again == events  # deterministic


def test_collect_events_rejects_a_backwards_step() -> None:
    with pytest.raises(ValueError, match="after"):
        collect_events([NewSourceSource(DATA)], t(3, 0), t(2, 0))
