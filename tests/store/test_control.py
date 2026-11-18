"""The run's command table, control.sqlite (phase-5.md §5b)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from harness.store.control import Command, ControlStore, Status

T = datetime(2026, 11, 18, 12, tzinfo=UTC)


def test_commands_are_read_in_order_and_after_a_seq(tmp_path: Path) -> None:
    c = ControlStore(tmp_path / "control.sqlite")
    kinds = ["pause", "step", "resume", "stop"]
    for i, k in enumerate(kinds):
        c.add_command(k, now=lambda i=i: T + timedelta(seconds=i))  # type: ignore[arg-type,misc]
    got = c.commands()
    assert [x.kind for x in got] == kinds and [x.seq for x in got] == [1, 2, 3, 4]
    assert [x.kind for x in c.commands(after=2)] == ["resume", "stop"]
    assert all(x.source == "user" for x in got)


def test_the_latest_status_is_the_current_state(tmp_path: Path) -> None:
    c = ControlStore(tmp_path / "control.sqlite")
    assert c.status() is None
    c.write_status(Status(state="starting", created_at=T))
    c.write_status(Status(state="running", clock=T, steps_done=3, pid=42, created_at=T))
    s = c.status()
    assert s is not None and s.state == "running" and s.steps_done == 3
    assert [x.state for x in c.statuses()] == ["starting", "running"]


def test_two_handles_on_one_file_see_each_other(tmp_path: Path) -> None:
    api, worker = ControlStore(tmp_path / "c.sqlite"), ControlStore(tmp_path / "c.sqlite")
    api.add_command("pause", now=lambda: T)
    assert [x.kind for x in worker.commands()] == ["pause"]
    worker.write_status(Status(state="paused", created_at=T))
    assert (st := api.status()) is not None and st.state == "paused"


def test_rows_cannot_be_changed_or_deleted(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    ControlStore(path).add_command("pause", now=lambda: T)
    raw = sqlite3.connect(path)
    for sql in ("UPDATE commands SET kind = 'stop'", "DELETE FROM commands"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            raw.execute(sql)


def test_naive_times_and_unknown_commands_are_refused() -> None:
    with pytest.raises(ValidationError):
        Command(seq=1, kind="pause", created_at=datetime(2026, 11, 18))
    with pytest.raises(ValidationError):
        Command(seq=1, kind="rewind", created_at=T)  # type: ignore[arg-type]
