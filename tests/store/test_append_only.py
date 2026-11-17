"""Nothing can update or delete a stored row in place: not the API, not raw SQL."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from store_samples import (
    SCENARIO_ID,
    sample_changelog,
    sample_directive,
    sample_escalation,
    sample_llm_call,
    sample_objects,
    sample_route,
    sample_run,
    sample_tool_call,
)

from harness.store import RunStore
from harness.store.schema import ALL_TABLES, LOG_TABLES, OBJECT_TABLES

FORBIDDEN_API = {"update", "delete", "remove", "replace", "upsert", "save", "patch"}


def test_api_has_no_update_or_delete(run_store: RunStore) -> None:
    views = (run_store.objects, run_store.objects.as_of(sample_objects()[0].created_at))
    for obj in (*views, run_store.logs):
        names = {n for n in dir(obj) if not n.startswith("_")}
        assert not names & FORBIDDEN_API, names & FORBIDDEN_API


@pytest.fixture
def filled_db(tmp_path: Path) -> Path:
    path = tmp_path / "store.sqlite"
    with RunStore.open(path, scenario_id=SCENARIO_ID) as store:
        for obj in sample_objects():
            store.objects.put(obj)
        store.logs.log_tool_call(sample_tool_call())
        store.logs.log_llm_call(sample_llm_call())
        store.logs.record_run(sample_run())
        store.logs.log_route(sample_route())
        store.logs.log_directive(sample_directive())
        store.logs.log_escalation(sample_escalation())
        store.logs.log_changelog(sample_changelog())
        from store_samples import T0

        from harness.store import ReplayDayRecord

        store.logs.log_replay_day(
            ReplayDayRecord(
                run_id="run_1",
                day="2026-10-01",
                clock_time=T0,
                events_seen=0,
                events_handled=0,
                llm_calls=0,
                tokens=0,
                created_at=T0,
            )
        )
    return path


def _raw(path: Path) -> sqlite3.Connection:
    """A raw connection opened the same way the store opens it (triggers fire on REPLACE too)."""
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA recursive_triggers = ON")
    return conn


@pytest.mark.parametrize("table", ALL_TABLES)
def test_raw_update_is_refused(filled_db: Path, table: str) -> None:
    conn = _raw(filled_db)
    assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] > 0
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(f"UPDATE {table} SET created_at = created_at")
    conn.close()


@pytest.mark.parametrize("table", ALL_TABLES)
def test_raw_delete_is_refused(filled_db: Path, table: str) -> None:
    conn = _raw(filled_db)
    count_before = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    assert count_before > 0  # an empty table would fire no trigger and prove nothing
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(f"DELETE FROM {table}")
    assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == count_before
    conn.close()


def test_insert_or_replace_is_refused(filled_db: Path) -> None:
    conn = _raw(filled_db)
    row = conn.execute("SELECT * FROM impact_estimates").fetchone()
    marks = ", ".join("?" for _ in row)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(f"INSERT OR REPLACE INTO impact_estimates VALUES ({marks})", row)
    conn.close()


def test_store_connection_refuses_replace_too(run_store: RunStore) -> None:
    """The store's own connection has recursive triggers on, so REPLACE cannot sneak past."""
    for obj in sample_objects():
        run_store.objects.put(obj)
    conn = run_store.db.connection
    row = conn.execute("SELECT * FROM claims").fetchone()
    marks = ", ".join("?" for _ in row)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(f"INSERT OR REPLACE INTO claims VALUES ({marks})", row)


def test_all_tables_covers_objects_and_logs() -> None:
    assert set(LOG_TABLES) == {
        "tool_calls",
        "llm_calls",
        "runs",
        "event_routes",
        "directives",
        "escalations",
        "changelog",
        "replay_days",
    }
    assert set(ALL_TABLES) == set(OBJECT_TABLES) | set(LOG_TABLES)
