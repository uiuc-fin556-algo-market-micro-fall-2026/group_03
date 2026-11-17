"""A canonical digest of a run store (phase-3.md §3e: "two runs give identical stores").

sha256 over every table, in a fixed order: core objects by ``(id, version)``, log tables in
insertion order (``seq``; ``runs`` by ``run_id``). Each row's validated JSON body is
re-serialised with sorted keys. Left out, because they are random or wall-clock by nature: the
``id`` of tool-call and LLM-call rows (random ``tcl_``/``llc_`` ids) and every ``latency_ms``.
See docs/decisions.md "Replay runner, budgets and checkpoints".
"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Any

from harness.store import RunStore
from harness.store.schema import LOG_TABLES, OBJECT_TABLES

_RANDOM_ID_TABLES = frozenset({"tool_calls", "llm_calls"})


def _clean(table: str, body: dict[str, Any]) -> dict[str, Any]:
    out = dict(body)
    out.pop("latency_ms", None)
    if table in _RANDOM_ID_TABLES:
        out.pop("id", None)
    return out


def store_digest(store: RunStore) -> str:
    h = sha256()
    for table in (*sorted(OBJECT_TABLES), *sorted(LOG_TABLES)):
        if table in OBJECT_TABLES:
            sql = f"SELECT body FROM {table} ORDER BY id, version"
        elif table == "runs":
            sql = "SELECT body FROM runs ORDER BY run_id"
        else:
            sql = f"SELECT body FROM {table} ORDER BY seq"
        h.update(f"\x00{table}\x00".encode())
        for (body,) in store.db.read(sql):
            row = _clean(table, json.loads(body))
            h.update(json.dumps(row, sort_keys=True, ensure_ascii=False).encode())
            h.update(b"\n")
    return h.hexdigest()
