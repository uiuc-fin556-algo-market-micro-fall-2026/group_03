"""Append-only, versioned store of core objects, with point-in-time (``as_of``) reads.

Rules (phase-2.md §2a, CLAUDE.md rule 8):

- ``put(obj)`` accepts version 1 of a new id, or exactly latest + 1 of an existing id, and never
  a ``created_at`` earlier than the previous version's (that would make ``as_of`` reads ambiguous).
- Nothing is ever updated or deleted; a change is a new version.
- ``as_of(t)`` returns a read-only view that sees, for each id, the latest version created at or
  before ``t``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, TypeVar

from harness.core.models import VersionedModel
from harness.core.timeutils import ensure_utc
from harness.store.schema import SPEC_BY_MODEL, SPEC_BY_PREFIX, Database, TableSpec, ts

M = TypeVar("M", bound=VersionedModel)


class StoreError(Exception):
    """A request the store cannot serve (unknown type, bad filter)."""


class VersionConflictError(StoreError):
    """``put`` was given a version that is not exactly latest + 1, or went back in time."""


def _spec_for_id(object_id: str) -> TableSpec:
    for prefix, spec in SPEC_BY_PREFIX.items():
        if object_id.startswith(prefix):
            return spec
    raise StoreError(f"id {object_id!r} has no known core object prefix")


def _spec_for_model(model: type[VersionedModel]) -> TableSpec:
    try:
        return SPEC_BY_MODEL[model]
    except KeyError:
        raise StoreError(f"{model!r} is not a core object type") from None


def _load(spec: TableSpec, body: str) -> VersionedModel:
    return spec.model.model_validate_json(body)


class StoreView:
    """Read access to the object store, optionally limited to rows created at or before a cutoff."""

    def __init__(self, db: Database, cutoff: datetime | None = None) -> None:
        self._db = db
        self._cutoff = ts(cutoff) if cutoff is not None else None
        self.cutoff = ensure_utc(cutoff) if cutoff is not None else None  # None: no cutoff

    # The cutoff condition for a table alias, and its parameters.
    def _visible(self, alias: str) -> tuple[str, tuple[Any, ...]]:
        if self._cutoff is None:
            return "1 = 1", ()
        return f"{alias}.created_at <= ?", (self._cutoff,)

    def get(self, object_id: str, version: int | None = None) -> VersionedModel | None:
        """The given version of ``object_id`` (latest visible if ``None``), or ``None``."""
        spec = _spec_for_id(object_id)
        cond, params = self._visible("t")
        if version is None:
            sql = (
                f"SELECT body FROM {spec.table} AS t WHERE t.id = ? AND {cond} "
                "ORDER BY t.version DESC LIMIT 1"
            )
            rows = self._db.read(sql, (object_id, *params))
        else:
            sql = f"SELECT body FROM {spec.table} AS t WHERE t.id = ? AND t.version = ? AND {cond}"
            rows = self._db.read(sql, (object_id, version, *params))
        return _load(spec, rows[0][0]) if rows else None

    def history(self, object_id: str) -> list[VersionedModel]:
        """Every visible version of ``object_id``, oldest first."""
        spec = _spec_for_id(object_id)
        cond, params = self._visible("t")
        sql = f"SELECT body FROM {spec.table} AS t WHERE t.id = ? AND {cond} ORDER BY t.version"
        return [_load(spec, row[0]) for row in self._db.read(sql, (object_id, *params))]

    def query(self, model: type[M], **filters: str | int | datetime | None) -> list[M]:
        """Latest visible version of every ``model`` object matching ``filters``.

        Filters apply to indexed columns only, and match on the version visible at the cutoff: an
        object whose later version changed a foreign key is found under its old value in an
        earlier view. ``None`` matches NULL.
        Results are ordered by ``created_at`` of that version, then ``id``.
        """
        spec = _spec_for_model(model)
        unknown = set(filters) - set(spec.filter_columns)
        if unknown:
            raise StoreError(
                f"cannot filter {model.__name__} on {sorted(unknown)}; "
                f"indexed columns are {list(spec.filter_columns)}"
            )
        cond, params = self._visible("t")
        inner, inner_params = self._visible("v")
        where = [
            cond,
            f"t.version = (SELECT MAX(v.version) FROM {spec.table} AS v "
            f"WHERE v.id = t.id AND {inner})",
        ]
        values: list[Any] = [*params, *inner_params]
        for name, value in sorted(filters.items()):
            if value is None:
                where.append(f"t.{name} IS NULL")
            else:
                where.append(f"t.{name} = ?")
                values.append(ts(value) if isinstance(value, datetime) else value)
        sql = (
            f"SELECT body FROM {spec.table} AS t WHERE {' AND '.join(where)} "
            "ORDER BY t.created_at, t.id"
        )
        rows = self._db.read(sql, tuple(values))
        return [model.model_validate_json(row[0]) for row in rows]


class ObjectStore(StoreView):
    """The writable store of one run. Every row is tagged with the run's ``scenario_id``."""

    def __init__(self, db: Database, scenario_id: str) -> None:
        super().__init__(db)
        self.scenario_id = scenario_id

    def as_of(self, t: datetime) -> StoreView:
        """A read-only view of the store as it was at ``t`` (inclusive). Naive ``t`` raises."""
        return StoreView(self._db, cutoff=t)

    def _scenario_id_of(self, obj: VersionedModel) -> str:
        # ASSUMPTION: objects without their own scenario link are tagged with the run's scenario
        # (one store per run). See docs/decisions.md "Object store: scenario_id column".
        own = getattr(obj, "scenario_id", None)
        if isinstance(own, str):
            return own
        if obj.id.startswith("scn_"):
            return obj.id
        return self.scenario_id

    def put(self, obj: VersionedModel) -> None:
        """Append ``obj``. Raises ``VersionConflictError`` unless it is exactly the next version."""
        if not isinstance(obj, VersionedModel):
            raise StoreError(f"{obj!r} is not a core object")
        spec = _spec_for_model(type(obj))
        created = ts(obj.created_at)
        fk_names = list(spec.foreign_keys)
        columns = ["id", "version", "created_at", "scenario_id", "schema_version", *fk_names]
        values: list[Any] = [obj.id, obj.version, created, self._scenario_id_of(obj)]
        values += [obj.schema_version, *(spec.foreign_keys[n](obj) for n in fk_names)]
        columns.append("body")
        values.append(obj.model_dump_json())
        marks = ", ".join("?" for _ in columns)
        with self._db.write() as conn:
            latest = conn.execute(
                f"SELECT version, created_at FROM {spec.table} WHERE id = ? "
                "ORDER BY version DESC LIMIT 1",
                (obj.id,),
            ).fetchone()
            expected = 1 if latest is None else latest[0] + 1
            if obj.version != expected:
                raise VersionConflictError(
                    f"{obj.id}: expected version {expected}, got {obj.version}"
                )
            if latest is not None and created < latest[1]:
                raise VersionConflictError(
                    f"{obj.id} v{obj.version}: created_at {created} is before "
                    f"v{latest[0]} created_at {latest[1]}"
                )
            conn.execute(
                f"INSERT INTO {spec.table} ({', '.join(columns)}) VALUES ({marks})", values
            )
