"""Which runs the API serves, and the ``as_of`` every read uses (phase-5.md §5a).

A run is a folder ``<runs root>/<run id>/`` holding ``store.sqlite`` (and, for a replay,
``run_manifest.json``). One store per run, and the scenario id comes from the scenario file, so
several runs can share a scenario.

ASSUMPTION (docs/decisions.md "API: runs, as_of"): ``/scenarios/{id}/...`` reads that scenario's
latest run (latest ``runs`` row ``created_at``, then run id), or the run named by ``?run=``.

**as_of.** Every read takes ``as_of`` (ISO 8601, with a zone). A naive or unparseable time is a
client error. Missing means the run's clock (the last time the run reached). A time after the
clock is limited to the clock: the run has not seen anything later, so nothing later is shown.
Every response repeats the ``as_of`` it used and the run's clock.

Nothing here returns a filesystem path or an environment value.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any

from harness.core.scenario_config import (
    ScenarioConfig,
    load_scenario,
    overridden_hash,
    with_budget_overrides,
)
from harness.core.timeutils import ensure_utc
from harness.store import RunRecord, RunStore

# The budget caps a run can override (scripts/replay.py --max-llm-calls / --max-tokens, POST /runs).
OVERRIDABLE_CAPS = ("max_llm_calls_per_run", "max_tokens_per_run")


class ApiError(Exception):
    """A request the API cannot serve; ``status`` is the HTTP status. ``code`` is a stable,
    machine-readable kind the frontend can act on (``old_run``), absent for ordinary errors."""

    def __init__(self, status: int, detail: str, code: str | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.code = code


OLD_RUN = "old_run"


def old_run(reason: str) -> ApiError:
    """409 for a run this version can't read: its store lacks newer tables, or its dataset or
    scenario file is gone or changed (docs/decisions.md "API: runs made by an older version")."""
    return ApiError(
        409,
        f"This run was made by an older version of the harness ({reason}), so this view can't "
        "show it. Choose another run, or start a new replay.",
        OLD_RUN,
    )


def parse_as_of(raw: str | None) -> datetime | None:
    """``None`` for no value; a tz-aware UTC datetime; ``ApiError(422)`` otherwise."""
    if raw is None or raw == "":
        return None
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "+", 1))
    except ValueError:
        raise ApiError(422, f"as_of {raw!r} is not an ISO 8601 time") from None
    if value.tzinfo is None:
        raise ApiError(422, f"as_of {raw!r} has no time zone (naive times are not allowed)")
    return ensure_utc(value)


@dataclass(frozen=True)
class RunInfo:
    run_id: str
    scenario_id: str
    created_at: datetime
    kind: str  # "replay" or "static"
    config_hash: str
    dataset_manifest: dict[str, Any]  # the dataset the run read (its runs row)
    store_path: Path
    manifest: dict[str, Any]  # run_manifest.json, {} when there is none (static runs)

    def summary(self) -> dict[str, Any]:
        """The fields the API shows: no paths, no hashes of local files."""
        m = self.manifest
        return {
            "run_id": self.run_id,
            "scenario_id": self.scenario_id,
            "kind": self.kind,
            "created_at": self.created_at,
            "start": m.get("start"),
            "end": m.get("end"),
            "step_seconds": m.get("step_seconds"),
            "orchestrator": m.get("orchestrator"),
            "finished": m.get("finished"),
            "dataset_id": (m.get("dataset_manifest") or {}).get("dataset_id"),
        }


def _record(store: RunStore) -> RunRecord | None:
    rows = store.db.read("SELECT body FROM runs ORDER BY created_at DESC, run_id DESC LIMIT 1")
    return RunRecord.model_validate_json(rows[0][0]) if rows else None


def _clock(store: RunStore, rec: RunRecord) -> datetime:
    """The last time the run reached: its last replay day, else its latest forecast, else start."""
    days = store.logs.replay_days(run_id=rec.run_id)
    if days:
        return max(d.clock_time for d in days)
    rows = store.db.read("SELECT MAX(created_at) FROM forecasts")
    if rows and rows[0][0]:
        return ensure_utc(datetime.fromisoformat(rows[0][0].replace("Z", "+00:00")))
    return rec.created_at


class RunRegistry:
    """The runs under one root folder, each store opened once and shared (reads only)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()
        self._stores: dict[str, RunStore] = {}

    def runs(self) -> list[RunInfo]:
        out: list[RunInfo] = []
        if not self.root.is_dir():
            return out
        for path in sorted(self.root.glob("*/store.sqlite")):
            info = self._info(path)
            if info is not None:
                out.append(info)
        return out

    def _info(self, path: Path) -> RunInfo | None:
        store = self._open(path.parent.name, path)
        if not store.db.schema_ready():
            return None  # a worker is creating this store right now: not a run yet
        rec = _record(store)
        if rec is None:
            return None
        manifest_path = path.parent / "run_manifest.json"
        manifest: dict[str, Any] = {}
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return RunInfo(
            run_id=rec.run_id,
            scenario_id=rec.scenario_id,
            created_at=rec.created_at,
            kind=str(manifest.get("kind", "static")),
            config_hash=rec.config_hash,
            dataset_manifest=dict(rec.dataset_manifest),
            store_path=path,
            manifest=manifest,
        )

    def _open(self, key: str, path: Path) -> RunStore:
        with self._lock:
            store = self._stores.get(key)
            if store is None:
                store = RunStore.open(path, scenario_id="", readonly=True)
                self._stores[key] = store
            return store

    def run(self, run_id: str) -> RunInfo:
        for info in self.runs():
            if info.run_id == run_id:
                return info
        raise ApiError(404, f"no run {run_id!r}")

    def for_scenario(self, scenario_id: str, run_id: str | None = None) -> RunInfo:
        mine = [r for r in self.runs() if r.scenario_id == scenario_id]
        if not mine:
            raise ApiError(404, f"no run of scenario {scenario_id!r}")
        if run_id is not None:
            for r in mine:
                if r.run_id == run_id:
                    return r
            raise ApiError(404, f"scenario {scenario_id!r} has no run {run_id!r}")
        return max(mine, key=lambda r: (r.created_at, r.run_id))

    def newest_first(self) -> list[RunInfo]:
        return sorted(self.runs(), key=lambda r: (r.created_at, r.run_id), reverse=True)

    def store(self, info: RunInfo) -> RunStore:
        return self._open(info.store_path.parent.name, info.store_path)

    def clock(self, info: RunInfo) -> datetime:
        store = self.store(info)
        rec = _record(store)
        assert rec is not None
        return _clock(store, rec)

    def close(self) -> None:
        with self._lock:
            for s in self._stores.values():
                s.close()
            self._stores.clear()


@dataclass(frozen=True)
class ReadAt:
    """One request's run, store and effective ``as_of``."""

    info: RunInfo
    store: RunStore
    as_of: datetime
    clock: datetime

    def meta(self) -> dict[str, Any]:
        return {
            "run_id": self.info.run_id,
            "scenario_id": self.info.scenario_id,
            "as_of": self.as_of,
            "run_clock": self.clock,
        }


def read_at(registry: RunRegistry, info: RunInfo, raw_as_of: str | None) -> ReadAt:
    clock = registry.clock(info)
    wanted = parse_as_of(raw_as_of)
    as_of = clock if wanted is None or wanted > clock else wanted
    return ReadAt(info, registry.store(info), as_of, clock)


def scenario_config(info: RunInfo) -> ScenarioConfig | None:
    """The run's scenario file, loaded, if it is still the file the run used (same sha256).

    Analysis and verify settings are not in the store, so the matrix and the evidence graph need
    them from here. ``None`` when the run recorded no scenario file (static runs) or the file has
    changed since (those endpoints then answer 409, never a guess).
    """
    raw = info.manifest.get("scenario_path")
    if not raw:
        return None
    path = Path(str(raw))
    if not path.is_file():
        return None
    cfg = load_scenario(path, created_at=info.created_at)
    if cfg.config_hash == info.config_hash:
        return cfg
    # A run with budget caps (make replay MAX_LLM_CALLS / MAX_TOKENS, POST /runs) hashes the file
    # plus the caps it was given, which may equal the file's own values. Those two caps are the
    # only overrides either can set, so try each combination at the manifest's values.
    budget = info.manifest.get("budget")
    if not isinstance(budget, dict):
        return None
    file_bytes = path.read_bytes()
    caps = [k for k in OVERRIDABLE_CAPS if k in budget]
    for n in range(1, len(caps) + 1):
        for keys in combinations(caps, n):
            overrides = {k: budget[k] for k in keys}
            if overridden_hash(file_bytes, overrides) == info.config_hash:
                return with_budget_overrides(cfg, overrides)
    return None
