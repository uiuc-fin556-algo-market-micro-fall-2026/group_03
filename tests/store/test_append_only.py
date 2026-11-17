"""Nothing can update or delete a stored row in place: not the API, not raw SQL."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from store_samples import SCENARIO_ID, sample_objects

from harness.store import RunStore
from harness.store.schema import ALL_TABLES

FORBIDDEN_API = {"update", "delete", "remove", "replace", "upsert", "save", "patch"}


def test_api_has_no_update_or_delete(run_store: RunStore) -> None:
    for obj in (run_store.objects, run_store.objects.as_of(sample_objects()[0].created_at)):
        names = {n for n in dir(obj) if not n.startswith("_")}
        assert not names & FORBIDDEN_API, names & FORBIDDEN_API


@pytest.fixture
def filled_db(tmp_path: Path) -> Path:
    path = tmp_path / "store.sqlite"
    with RunStore.open(path, scenario_id=SCENARIO_ID) as store:
        for obj in sample_objects():
            store.objects.put(obj)
    return path


def _raw(path: Path) -> sqlite3.Connection:
    """A raw connection opened the same way the store opens it (triggers fire on REPLACE too)."""
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA recursive_triggers = ON")
    return conn


@pytest.mark.parametrize("table", ALL_TABLES)
def test_raw_update_is_refused(filled_db: Path, table: str) -> None:
    conn = _raw(filled_db)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(f"UPDATE {table} SET created_at = created_at")
    conn.close()


@pytest.mark.parametrize("table", ALL_TABLES)
def test_raw_delete_is_refused(filled_db: Path, table: str) -> None:
    conn = _raw(filled_db)
    # A DELETE on an empty table touches no row, so no trigger fires; the tables with rows prove it.
    count_before = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    if count_before:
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
