"""The canonical on-disk data format: defined once here, validated on every write and read.

A dataset is a folder holding ``manifest.json`` and one file per table (see ``TABLE_PATHS``).
Every table has a fixed pyarrow schema in ``SCHEMAS``; every timestamp is ``timestamp[us, tz=UTC]``.
Anything that produces a dataset (the synthetic generator, a recorded-data downloader) writes it
with :func:`write_table` / :func:`write_manifest`; anything that reads one uses :func:`read_table` /
:func:`read_manifest`. Changing a schema means bumping ``DATASET_SCHEMA_VERSION`` and logging it in
``docs/decisions.md`` (CLAUDE.md rule 9).

Only the folders and files named here belong to the format. This module, and everything else in
``harness.data``, reads nothing else in a dataset folder.

See ``docs/phases/phase-1.md`` §1b "Canonical data format".
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Self

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from harness.core.timeutils import UtcDatetime, ensure_utc

DATASET_SCHEMA_VERSION = "1.1"  # 1.1: optional manifest fields inputs_sha256, notes
SUPPORTED_MAJOR = 1
MANIFEST_PATH = "manifest.json"

_TS = pa.timestamp("us", tz="UTC")


def _req(name: str, typ: Any) -> Any:
    return pa.field(name, typ, nullable=False)


def _opt(name: str, typ: Any) -> Any:
    return pa.field(name, typ, nullable=True)


SCHEMAS: dict[str, Any] = {
    "contracts": pa.schema(
        [
            _req("contract_id", pa.string()),
            _req("venue", pa.string()),
            _req("title", pa.string()),
            _req("outcome_label", pa.string()),
            _req("opens_at", _TS),
            _req("resolves_at", _TS),
            _opt("resolved_at", _TS),  # when the resolution became public
            _opt("resolution", pa.string()),  # "yes" | "no"
        ]
    ),
    "quotes": pa.schema(
        [
            _req("ts", _TS),
            _req("venue", pa.string()),
            _req("contract_id", pa.string()),
            _opt("bid", pa.float64()),  # probabilities in [0, 1]
            _opt("ask", pa.float64()),
            _opt("last", pa.float64()),
            _req("volume", pa.float64()),
        ]
    ),
    "bars": pa.schema(
        [
            _req("ts", _TS),
            _req("ticker", pa.string()),
            _req("open", pa.float64()),
            _req("high", pa.float64()),
            _req("low", pa.float64()),
            _req("close", pa.float64()),
            _req("volume", pa.float64()),
        ]
    ),
    "factors": pa.schema(
        [
            _req("ts", _TS),
            _req("factor_id", pa.string()),
            _req("value_return", pa.float64()),
        ]
    ),
    "entities": pa.schema(
        [
            _req("entity_id", pa.string()),
            _req("kind", pa.string()),
            _req("name", pa.string()),
            _req("attributes_json", pa.string()),  # a JSON object
        ]
    ),
    "documents": pa.schema(
        [
            _req("doc_id", pa.string()),
            _req("published_at", _TS),
            _req("source_type", pa.string()),
            _req("source_url", pa.string()),
            _req("actor_ids", pa.list_(pa.string())),
            _req("title", pa.string()),
            _req("text", pa.string()),
        ]
    ),
}

TABLE_PATHS: dict[str, str] = {
    "contracts": "markets/contracts.parquet",
    "quotes": "markets/quotes.parquet",
    "bars": "prices/bars.parquet",
    "factors": "factors/factors.parquet",
    "entities": "entities/entities.parquet",
    "documents": "text/documents.jsonl",
}

# Primary key of each table: no two rows may share it.
KEYS: dict[str, list[str]] = {
    "contracts": ["contract_id", "venue"],
    "quotes": ["ts", "venue", "contract_id"],
    "bars": ["ts", "ticker"],
    "factors": ["ts", "factor_id"],
    "entities": ["entity_id"],
    "documents": ["doc_id"],
}

# String columns that must not be empty or whitespace.
_NON_BLANK: dict[str, list[str]] = {
    "contracts": ["contract_id", "venue", "title", "outcome_label"],
    "quotes": ["venue", "contract_id"],
    "bars": ["ticker"],
    "factors": ["factor_id"],
    "entities": ["entity_id", "kind", "name"],
    "documents": ["doc_id", "source_type", "source_url"],
}


class DatasetError(ValueError):
    """A dataset, table or manifest does not follow the canonical format."""


# ------------------------------------------------------------------ versions and manifest


def check_schema_version(version: str) -> str:
    """Accept ``"<major>.<minor>"`` with a supported major; raise ``DatasetError`` otherwise."""
    m = re.fullmatch(r"(\d+)\.(\d+)", version)
    if m is None:
        raise DatasetError(f"malformed schema_version {version!r} (expected '<major>.<minor>')")
    if int(m.group(1)) != SUPPORTED_MAJOR:
        raise DatasetError(
            f"unsupported dataset schema_version {version!r} (this code reads {SUPPORTED_MAJOR}.x)"
        )
    return version


class Manifest(BaseModel):
    """``manifest.json``: what the dataset is, where it came from and what time it covers."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    dataset_id: str
    schema_version: str
    source: Literal["synthetic", "recorded"]
    created_at: UtcDatetime
    coverage_start: UtcDatetime
    coverage_end: UtcDatetime
    producer: str  # the generator or downloader that wrote the dataset
    producer_version: str
    seed: int | None = None  # synthetic only
    # 1.1: sha256 over the raw inputs a recorded dataset was built from (required when recorded).
    inputs_sha256: str | None = None
    # 1.1: plain-language notes on how the data was made (e.g. how date-only times were stamped).
    notes: list[str] = Field(default_factory=list)

    @field_validator("schema_version")
    @classmethod
    def _known_version(cls, value: str) -> str:
        return check_schema_version(value)

    @field_validator("dataset_id", "producer", "producer_version")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty or whitespace")
        return value

    @field_validator("inputs_sha256")
    @classmethod
    def _sha256_hex(cls, value: str | None) -> str | None:
        if value is not None and re.fullmatch(r"[0-9a-f]{64}", value) is None:
            raise ValueError("must be 64 lowercase hex characters (a sha256 digest)")
        return value

    @field_validator("notes")
    @classmethod
    def _notes_not_blank(cls, value: list[str]) -> list[str]:
        if any(not note.strip() for note in value):
            raise ValueError("notes must not be empty or whitespace")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.coverage_start > self.coverage_end:
            raise ValueError("coverage_start must not be after coverage_end")
        if self.source == "synthetic" and self.seed is None:
            raise ValueError("synthetic datasets must record their seed")
        if self.source == "recorded" and self.seed is not None:
            raise ValueError("recorded datasets have no seed")
        if self.source == "recorded" and self.inputs_sha256 is None:
            raise ValueError("recorded datasets must record inputs_sha256 (raw-input hash)")
        return self


def write_manifest(dataset_dir: Path | str, manifest: Manifest) -> None:
    path = Path(dataset_dir) / MANIFEST_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def read_manifest(dataset_dir: Path | str) -> Manifest:
    path = Path(dataset_dir) / MANIFEST_PATH
    if not path.is_file():
        raise DatasetError(f"missing manifest: {path}")
    return Manifest.model_validate_json(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ building and validating tables


def _check_timestamp_column(table: str, column: str, values: pd.Series) -> pd.Series:
    """Timestamps must be tz-aware UTC. Naive is a ``ValueError`` (rule 2)."""
    dtype = values.dtype
    if isinstance(dtype, pd.DatetimeTZDtype):
        if str(dtype.tz) != "UTC":
            raise DatasetError(f"{table}.{column}: timestamps must be UTC, got {dtype.tz}")
        return values
    if pd.api.types.is_datetime64_dtype(dtype):
        if values.notna().any():
            raise ValueError(f"{table}.{column}: naive timestamps not allowed (use UTC)")
        localized: pd.Series = values.dt.tz_localize("UTC")  # all-null: no instant to misread
        return localized
    converted: list[datetime | None] = []
    for v in values:
        if v is None or v is pd.NaT or (isinstance(v, float) and math.isnan(v)):
            converted.append(None)
        elif isinstance(v, datetime):
            if v.tzinfo is None or v.utcoffset() is None:
                raise ValueError(f"{table}.{column}: naive timestamp not allowed: {v!r}")
            if v.utcoffset() != pd.Timedelta(0):
                raise DatasetError(f"{table}.{column}: timestamps must be UTC, got {v!r}")
            converted.append(v)
        else:
            raise DatasetError(f"{table}.{column}: expected timestamps, got {type(v).__name__}")
    return pd.Series(converted, index=values.index, dtype=object)


def to_table(name: str, df: pd.DataFrame) -> Any:
    """Convert a DataFrame to a validated ``pa.Table`` with the canonical schema of ``name``."""
    sch = SCHEMAS[name]
    if set(df.columns) != set(sch.names) or len(df.columns) != len(sch.names):
        raise DatasetError(f"{name}: columns must be exactly {sch.names}, got {list(df.columns)}")
    df = df.loc[:, sch.names].reset_index(drop=True)
    for field in sch:
        if pa.types.is_timestamp(field.type):
            df[field.name] = _check_timestamp_column(name, field.name, df[field.name])
    try:
        table = pa.Table.from_pandas(df, schema=sch, preserve_index=False, safe=True)
    except (pa.ArrowException, TypeError, ValueError) as exc:
        raise DatasetError(f"{name}: cannot convert to canonical schema: {exc}") from exc
    return validate_table(name, table.replace_schema_metadata(None))


def validate_table(name: str, table: Any) -> Any:
    """Check ``table`` against the canonical schema and value rules; return it unchanged."""
    sch = SCHEMAS[name]
    if not table.schema.equals(sch, check_metadata=False):
        raise DatasetError(f"{name}: schema mismatch\nexpected:\n{sch}\ngot:\n{table.schema}")
    for field in sch:
        if not field.nullable and table.column(field.name).null_count:
            raise DatasetError(f"{name}.{field.name}: null values in a required column")
    df = table.to_pandas()
    for column in _NON_BLANK[name]:
        if (df[column].str.strip() == "").any():
            raise DatasetError(f"{name}.{column}: empty or whitespace values")
    for field in sch:
        if pa.types.is_floating(field.type):
            col = df[field.name].dropna()
            if not col.map(math.isfinite).all():
                raise DatasetError(f"{name}.{field.name}: values must be finite")
    if df.duplicated(subset=KEYS[name]).any():
        raise DatasetError(f"{name}: duplicate rows for key {KEYS[name]}")
    _VALUE_CHECKS[name](df)
    return table


def _check_contracts(df: pd.DataFrame) -> None:
    res = df["resolution"].dropna()
    if not res.isin(["yes", "no"]).all():
        raise DatasetError("contracts.resolution must be 'yes', 'no' or null")
    if (df["resolution"].isna() != df["resolved_at"].isna()).any():
        raise DatasetError("contracts: resolution and resolved_at must be both set or both null")
    if (df["opens_at"] > df["resolves_at"]).any():
        raise DatasetError("contracts: opens_at after resolves_at")
    if (df["resolved_at"] < df["opens_at"]).any():
        raise DatasetError("contracts: resolved_at before opens_at")


def _check_quotes(df: pd.DataFrame) -> None:
    for column in ("bid", "ask", "last"):
        col = df[column].dropna()
        if ((col < 0.0) | (col > 1.0)).any():
            raise DatasetError(f"quotes.{column}: prices must be in [0, 1]")
    if (df["bid"] > df["ask"]).any():
        raise DatasetError("quotes: bid above ask")
    if (df["volume"] < 0).any():
        raise DatasetError("quotes.volume must be >= 0")


def _check_bars(df: pd.DataFrame) -> None:
    prices = df[["open", "high", "low", "close"]]
    if (prices <= 0).any().any():
        raise DatasetError("bars: prices must be positive")
    if (df["high"] < prices.max(axis=1)).any():
        raise DatasetError("bars: high below open/low/close")
    if (df["low"] > prices.min(axis=1)).any():
        raise DatasetError("bars: low above open/high/close")
    if (df["volume"] < 0).any():
        raise DatasetError("bars.volume must be >= 0")


def _check_factors(df: pd.DataFrame) -> None:
    return None  # finite, non-null and unique keys are checked for every table


def _check_entities(df: pd.DataFrame) -> None:
    for value in df["attributes_json"]:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"entities.attributes_json must be a JSON object: {exc}") from exc
        if not isinstance(parsed, dict):
            raise DatasetError("entities.attributes_json must be a JSON object")


def _check_documents(df: pd.DataFrame) -> None:
    for ids in df["actor_ids"]:
        if any(i is None or not str(i).strip() for i in ids):
            raise DatasetError("documents.actor_ids: empty or null actor id")


_VALUE_CHECKS: dict[str, Callable[[pd.DataFrame], None]] = {
    "contracts": _check_contracts,
    "quotes": _check_quotes,
    "bars": _check_bars,
    "factors": _check_factors,
    "entities": _check_entities,
    "documents": _check_documents,
}


# ------------------------------------------------------------------ reading and writing files


def write_table(dataset_dir: Path | str, name: str, data: pd.DataFrame | Any) -> None:
    """Validate ``data`` (DataFrame or ``pa.Table``) and write it to its canonical path."""
    table = to_table(name, data) if isinstance(data, pd.DataFrame) else validate_table(name, data)
    path = Path(dataset_dir) / TABLE_PATHS[name]
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".jsonl":
        _write_jsonl(path, table)
    else:
        pq.write_table(table, path)


def read_table(dataset_dir: Path | str, name: str) -> Any:
    """Read one canonical table and validate it; ``DatasetError`` if missing or invalid."""
    path = Path(dataset_dir) / TABLE_PATHS[name]
    if not path.is_file():
        raise DatasetError(f"missing table file: {path}")
    if path.suffix == ".jsonl":
        table = _read_jsonl(name, path)
    else:
        try:
            table = pq.read_table(path)
        except pa.ArrowException as exc:
            raise DatasetError(f"{name}: cannot read {path}: {exc}") from exc
    return validate_table(name, table.replace_schema_metadata(None))


def _write_jsonl(path: Path, table: Any) -> None:
    lines = []
    for row in table.to_pylist():
        out = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in row.items()}
        lines.append(json.dumps(out, ensure_ascii=False))
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def _read_jsonl(name: str, path: Path) -> Any:
    sch = SCHEMAS[name]
    ts_fields = [f.name for f in sch if pa.types.is_timestamp(f.type)]
    rows = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
        if not isinstance(row, dict) or set(row) != set(sch.names):
            got = sorted(row) if isinstance(row, dict) else type(row).__name__
            raise DatasetError(f"{path}:{lineno}: keys must be exactly {sch.names}, got {got}")
        for f in ts_fields:
            if not isinstance(row[f], str):
                raise DatasetError(f"{path}:{lineno}: {f} must be an ISO-8601 string")
            row[f] = ensure_utc(datetime.fromisoformat(row[f]))
        rows.append(row)
    try:
        return pa.Table.from_pylist(rows, schema=sch)
    except (pa.ArrowException, TypeError, ValueError) as exc:
        raise DatasetError(f"{name}: {path} does not match the canonical schema: {exc}") from exc
