"""Read-only opens (phase 5b fix): the API reads run stores and control files while a worker
writes them. A reader must never take the write lock (the schema statements did), so it can open
and read while a writer holds an open transaction, and it can't write."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness.core.models import Scenario
from harness.store import RunStore
from harness.store.control import ControlStore, Status

T = datetime(2026, 11, 3, tzinfo=UTC)


def test_a_reader_opens_and_reads_while_a_writer_holds_a_transaction(tmp_path: Path) -> None:
    path = tmp_path / "store.sqlite"
    with RunStore.open(path, scenario_id="scn_t") as w:
        w.objects.put(Scenario(id="scn_t", created_at=T, question="q?", driver_market_ids=["m"]))
        w.db.connection.execute("BEGIN IMMEDIATE")  # the worker, mid-write
        w.db.connection.execute(
            "INSERT INTO runs (run_id, scenario_id, created_at, body) VALUES ('r', 's', 'x', '{}')"
        )
        t0 = time.monotonic()
        with RunStore.open(path, scenario_id="", readonly=True) as r:
            assert r.objects.get("scn_t") is not None  # committed data is readable
            assert r.db.read("SELECT COUNT(*) FROM runs")[0][0] == 0  # uncommitted is not
        assert time.monotonic() - t0 < 2, "the reader waited for the writer"
        w.db.connection.execute("ROLLBACK")


def test_a_reader_cannot_write(tmp_path: Path) -> None:
    path = tmp_path / "store.sqlite"
    RunStore.open(path, scenario_id="scn_t").close()
    with (
        RunStore.open(path, scenario_id="", readonly=True) as r,
        pytest.raises(sqlite3.OperationalError, match="readonly"),
    ):
        r.db.connection.execute("CREATE TABLE x (a)")


def test_a_read_only_control_file(tmp_path: Path) -> None:
    path = tmp_path / "control.sqlite"
    w = ControlStore(path)
    w.write_status(Status(state="running", created_at=T))
    w._conn.execute("BEGIN IMMEDIATE")
    r = ControlStore(path, readonly=True)
    st = r.status()
    assert st is not None and st.state == "running"
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        r.add_command("pause")
    w._conn.execute("ROLLBACK")
    r.close()
    w.close()


def test_a_missing_file_is_not_created_by_a_reader(tmp_path: Path) -> None:
    with pytest.raises(sqlite3.OperationalError):
        RunStore.open(tmp_path / "nope.sqlite", scenario_id="", readonly=True)
    assert not (tmp_path / "nope.sqlite").exists()


def test_a_store_is_ready_only_once_its_schema_is_committed(tmp_path: Path) -> None:
    """The gap between a writer creating the file and committing its tables."""
    path = tmp_path / "store.sqlite"
    raw = sqlite3.connect(path)  # the file exists, the tables don't (yet)
    raw.execute("CREATE TABLE placeholder (a)")
    raw.commit()
    with RunStore.open(path, scenario_id="", readonly=True) as r:
        assert r.db.schema_ready() is False
    raw.close()
    RunStore.open(path, scenario_id="scn_t").close()  # the writer commits the schema
    with RunStore.open(path, scenario_id="", readonly=True) as r:
        assert r.db.schema_ready() is True


def test_the_api_skips_a_store_that_is_not_ready(tmp_path: Path) -> None:
    from harness.api.runs import RunRegistry

    run = tmp_path / "runs" / "half"
    run.mkdir(parents=True)
    raw = sqlite3.connect(run / "store.sqlite")
    raw.execute("CREATE TABLE placeholder (a)")
    raw.commit()
    raw.close()
    reg = RunRegistry(tmp_path / "runs")
    assert reg.runs() == []  # not an error, just not a run yet
    reg.close()
