"""Canonical data format: one schema per table, validated on write and on read (phase-1.md §1b)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pydantic import ValidationError

from harness.data import schema
from harness.data.schema import (
    DATASET_SCHEMA_VERSION,
    MANIFEST_PATH,
    SCHEMAS,
    TABLE_PATHS,
    DatasetError,
    Manifest,
    check_schema_version,
    read_manifest,
    read_table,
    to_table,
    validate_table,
    write_manifest,
    write_table,
)

T0 = pd.Timestamp("2026-11-02T00:00:00", tz="UTC")


def ts(*hours: int) -> list[pd.Timestamp]:
    return [T0 + pd.Timedelta(hours=h) for h in hours]


def contracts_df(**over: Any) -> pd.DataFrame:
    data: dict[str, Any] = {
        "contract_id": ["C1", "C1"],
        "venue": ["V1", "V2"],
        "title": ["Contract one", "Contract one"],
        "outcome_label": ["yes", "yes"],
        "opens_at": ts(0, 0),
        "resolves_at": ts(48, 48),
        "resolved_at": [T0 + pd.Timedelta(hours=50), pd.NaT],
        "resolution": ["yes", None],
    }
    data.update(over)
    return pd.DataFrame(data)


def quotes_df(**over: Any) -> pd.DataFrame:
    data: dict[str, Any] = {
        "ts": ts(0, 1),
        "venue": ["V1", "V1"],
        "contract_id": ["C1", "C1"],
        "bid": [0.40, None],
        "ask": [0.42, None],
        "last": [0.41, 0.43],
        "volume": [10.0, 0.0],
    }
    data.update(over)
    return pd.DataFrame(data)


def bars_df(**over: Any) -> pd.DataFrame:
    data: dict[str, Any] = {
        "ts": ts(13, 14),
        "ticker": ["T1", "T1"],
        "open": [10.0, 10.5],
        "high": [11.0, 10.9],
        "low": [9.5, 10.1],
        "close": [10.5, 10.2],
        "volume": [100.0, 50.0],
    }
    data.update(over)
    return pd.DataFrame(data)


def factors_df(**over: Any) -> pd.DataFrame:
    data: dict[str, Any] = {
        "ts": ts(13, 13),
        "factor_id": ["F1", "F2"],
        "value_return": [0.001, -0.002],
    }
    data.update(over)
    return pd.DataFrame(data)


def entities_df(**over: Any) -> pd.DataFrame:
    data: dict[str, Any] = {
        "entity_id": ["E1", "E2"],
        "kind": ["company", "actor"],
        "name": ["Company one", "Actor two"],
        "attributes_json": ['{"sector": "x"}', "{}"],
    }
    data.update(over)
    return pd.DataFrame(data)


def documents_df(**over: Any) -> pd.DataFrame:
    data: dict[str, Any] = {
        "doc_id": ["D1", "D2"],
        "published_at": ts(1, 2),
        "source_type": ["news", "statement"],
        "source_url": ["synthetic://news/D1", "synthetic://news/D2"],
        "actor_ids": [["E2"], []],
        "title": ["First", "Second"],
        "text": ["Some text.", "More text."],
    }
    data.update(over)
    return pd.DataFrame(data)


VALID = {
    "contracts": contracts_df,
    "quotes": quotes_df,
    "bars": bars_df,
    "factors": factors_df,
    "entities": entities_df,
    "documents": documents_df,
}


def manifest(**over: Any) -> Manifest:
    data: dict[str, Any] = {
        "dataset_id": "unit",
        "schema_version": DATASET_SCHEMA_VERSION,
        "source": "synthetic",
        "created_at": datetime(2026, 11, 16, tzinfo=UTC),
        "coverage_start": datetime(2026, 11, 2, tzinfo=UTC),
        "coverage_end": datetime(2026, 11, 4, tzinfo=UTC),
        "producer": "tests",
        "producer_version": "0",
        "seed": 1,
    }
    data.update(over)
    return Manifest(**data)


# ------------------------------------------------------------------ the format itself


def test_every_table_has_a_schema_and_a_path() -> None:
    assert set(SCHEMAS) == set(TABLE_PATHS) == set(VALID)
    assert TABLE_PATHS["documents"] == "text/documents.jsonl"
    assert TABLE_PATHS["quotes"] == "markets/quotes.parquet"


def test_all_timestamps_are_microsecond_utc() -> None:
    for name, sch in SCHEMAS.items():
        for field in sch:
            if pa.types.is_timestamp(field.type):
                assert field.type == pa.timestamp("us", tz="UTC"), (name, field.name)


def test_harness_data_never_mentions_the_sealed_folder() -> None:
    pkg = Path(schema.__file__).parent
    for path in pkg.rglob("*.py"):
        assert "truth" not in path.read_text().lower(), path


# ------------------------------------------------------------------ round trips


@pytest.mark.parametrize("name", sorted(VALID))
def test_write_then_read_round_trips(name: str, tmp_path: Path) -> None:
    table = to_table(name, VALID[name]())
    write_table(tmp_path, name, table)
    assert (tmp_path / TABLE_PATHS[name]).exists()
    back = read_table(tmp_path, name)
    assert back.equals(table)
    assert back.schema.equals(SCHEMAS[name])


@pytest.mark.parametrize("name", sorted(VALID))
def test_writes_are_byte_identical(name: str, tmp_path: Path) -> None:
    write_table(tmp_path / "a", name, VALID[name]())
    write_table(tmp_path / "b", name, VALID[name]())
    a = (tmp_path / "a" / TABLE_PATHS[name]).read_bytes()
    b = (tmp_path / "b" / TABLE_PATHS[name]).read_bytes()
    assert a == b


def test_write_table_accepts_a_dataframe(tmp_path: Path) -> None:
    write_table(tmp_path, "quotes", quotes_df())
    assert read_table(tmp_path, "quotes").num_rows == 2


def test_documents_are_jsonl_with_utc_iso_timestamps(tmp_path: Path) -> None:
    write_table(tmp_path, "documents", documents_df())
    lines = (tmp_path / TABLE_PATHS["documents"]).read_text().splitlines()
    first = json.loads(lines[0])
    assert list(first) == SCHEMAS["documents"].names
    assert first["published_at"] == "2026-11-02T01:00:00+00:00"


def test_manifest_round_trips(tmp_path: Path) -> None:
    m = manifest()
    write_manifest(tmp_path, m)
    assert (tmp_path / MANIFEST_PATH).exists()
    assert read_manifest(tmp_path) == m


# ------------------------------------------------------------------ rejections


def test_missing_column_rejected() -> None:
    with pytest.raises(DatasetError, match="columns"):
        to_table("quotes", quotes_df().drop(columns=["volume"]))


def test_extra_column_rejected() -> None:
    with pytest.raises(DatasetError, match="columns"):
        to_table("quotes", quotes_df(extra=[1, 2]))


def test_wrong_type_rejected() -> None:
    with pytest.raises(DatasetError):
        to_table("quotes", quotes_df(volume=["a", "b"]))


def test_validate_table_rejects_a_different_schema() -> None:
    bad = pa.table({"ts": pa.array([1, 2])})
    with pytest.raises(DatasetError, match="schema"):
        validate_table("quotes", bad)


def test_naive_timestamps_rejected() -> None:
    naive = [pd.Timestamp("2026-11-02T00:00"), pd.Timestamp("2026-11-02T01:00")]
    with pytest.raises(ValueError, match="naive"):
        to_table("quotes", quotes_df(ts=naive))


def test_non_utc_timestamps_rejected() -> None:
    other = [t.tz_convert("America/New_York") for t in ts(0, 1)]
    with pytest.raises(DatasetError, match="UTC"):
        to_table("quotes", quotes_df(ts=other))


def test_nanosecond_timestamps_rejected() -> None:
    nano = [T0 + pd.Timedelta(nanoseconds=1), T0 + pd.Timedelta(hours=1)]
    with pytest.raises(DatasetError):
        to_table("quotes", quotes_df(ts=nano))


def test_naive_document_timestamp_rejected(tmp_path: Path) -> None:
    write_table(tmp_path, "documents", documents_df())
    path = tmp_path / TABLE_PATHS["documents"]
    path.write_text(path.read_text().replace("+00:00", ""))
    with pytest.raises(ValueError, match="naive"):
        read_table(tmp_path, "documents")


def test_document_with_unknown_key_rejected(tmp_path: Path) -> None:
    write_table(tmp_path, "documents", documents_df())
    path = tmp_path / TABLE_PATHS["documents"]
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["extra"] = 1
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    with pytest.raises(DatasetError, match="keys"):
        read_table(tmp_path, "documents")


@pytest.mark.parametrize(
    ("name", "over", "match"),
    [
        ("contracts", {"resolution": ["maybe", None]}, "resolution"),
        ("contracts", {"resolution": [None, None]}, "resolution"),
        (
            "contracts",
            {"opens_at": ts(0, 1), "resolved_at": [pd.NaT, T0], "resolution": [None, "no"]},
            "before",
        ),
        ("contracts", {"opens_at": ts(49, 0)}, "opens_at"),
        ("contracts", {"venue": ["V1", "V1"]}, "duplicate"),
        ("contracts", {"contract_id": ["", "C1"]}, "empty"),
        ("contracts", {"title": [None, "x"]}, "null"),
        ("quotes", {"last": [1.2, 0.5]}, r"\[0, 1\]"),
        ("quotes", {"bid": [0.5, None], "ask": [0.4, None]}, "bid"),
        ("quotes", {"volume": [-1.0, 0.0]}, "volume"),
        ("quotes", {"last": [float("inf"), 0.5]}, r"finite|\[0, 1\]"),
        ("quotes", {"ts": ts(0, 0)}, "duplicate"),
        ("bars", {"high": [9.0, 10.9]}, "high"),
        ("bars", {"low": [10.6, 10.1]}, "low"),
        ("bars", {"close": [-1.0, 10.2], "low": [-2.0, 10.1]}, "positive"),
        ("factors", {"value_return": [float("nan"), 0.0]}, "null"),
        ("entities", {"attributes_json": ["[1, 2]", "{}"]}, "JSON object"),
        ("entities", {"attributes_json": ["{bad", "{}"]}, "JSON object"),
        ("entities", {"entity_id": ["E1", "E1"]}, "duplicate"),
        ("documents", {"doc_id": ["D1", "D1"]}, "duplicate"),
    ],
)
def test_bad_values_rejected(name: str, over: dict[str, Any], match: str) -> None:
    with pytest.raises(DatasetError, match=match):
        to_table(name, VALID[name](**over))


def test_read_table_validates_what_is_on_disk(tmp_path: Path) -> None:
    path = tmp_path / TABLE_PATHS["quotes"]
    path.parent.mkdir(parents=True)
    pq.write_table(pa.table({"ts": pa.array([1])}), path)
    with pytest.raises(DatasetError, match="schema"):
        read_table(tmp_path, "quotes")


def test_read_table_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="missing"):
        read_table(tmp_path, "bars")


def test_unknown_table_name() -> None:
    with pytest.raises(KeyError):
        to_table("nope", pd.DataFrame())


# ------------------------------------------------------------------ manifest and versions


@pytest.mark.parametrize("version", ["1.0", "1.1", "1.12"])
def test_known_major_version_accepted(version: str) -> None:
    check_schema_version(version)


@pytest.mark.parametrize("version", ["2.0", "0.9", "1", "x.y", "", "1.0.0"])
def test_unknown_major_or_malformed_version_refused(version: str) -> None:
    with pytest.raises(DatasetError):
        check_schema_version(version)


def test_manifest_refuses_unknown_major_version(tmp_path: Path) -> None:
    write_manifest(tmp_path, manifest())
    path = tmp_path / MANIFEST_PATH
    path.write_text(path.read_text().replace(f'"{DATASET_SCHEMA_VERSION}"', '"2.0"'))
    with pytest.raises((DatasetError, ValidationError)):
        read_manifest(tmp_path)


def test_manifest_rejects_naive_datetimes(tmp_path: Path) -> None:
    write_manifest(tmp_path, manifest())
    path = tmp_path / MANIFEST_PATH
    path.write_text(path.read_text().replace("Z", "").replace("+00:00", ""))
    with pytest.raises(ValidationError, match="naive"):
        read_manifest(tmp_path)


def test_manifest_seed_rules() -> None:
    with pytest.raises(ValidationError, match="seed"):
        manifest(seed=None)
    with pytest.raises(ValidationError, match="seed"):
        manifest(source="recorded", seed=3, inputs_sha256=HASH)
    assert manifest(source="recorded", seed=None, inputs_sha256=HASH).seed is None


HASH = "ab" * 32


def test_schema_version_is_1_1() -> None:
    # 1.1 added the optional manifest fields inputs_sha256 and notes (docs/decisions.md, 7b).
    assert DATASET_SCHEMA_VERSION == "1.1"


def test_manifest_new_fields_default_empty() -> None:
    m = manifest()
    assert m.inputs_sha256 is None
    assert m.notes == []


def test_manifest_1_0_file_still_loads(tmp_path: Path) -> None:
    data = manifest().model_dump(mode="json")
    del data["inputs_sha256"], data["notes"]
    data["schema_version"] = "1.0"
    (tmp_path / MANIFEST_PATH).write_text(json.dumps(data))
    loaded = read_manifest(tmp_path)
    assert loaded.schema_version == "1.0"
    assert loaded.inputs_sha256 is None and loaded.notes == []


def test_manifest_recorded_fields_round_trip(tmp_path: Path) -> None:
    m = manifest(
        source="recorded",
        seed=None,
        inputs_sha256=HASH,
        notes=["date-only documents are stamped at the end of that day (UTC)"],
    )
    write_manifest(tmp_path, m)
    assert read_manifest(tmp_path) == m


def test_manifest_recorded_needs_inputs_hash() -> None:
    with pytest.raises(ValidationError, match="inputs_sha256"):
        manifest(source="recorded", seed=None)


@pytest.mark.parametrize("bad", ["", "abc", "AB" * 32, "g" * 64, "ab" * 33])
def test_manifest_inputs_hash_must_be_sha256_hex(bad: str) -> None:
    with pytest.raises(ValidationError, match="inputs_sha256"):
        manifest(source="recorded", seed=None, inputs_sha256=bad)


def test_manifest_notes_not_blank() -> None:
    with pytest.raises(ValidationError, match="notes"):
        manifest(notes=["ok", "  "])


def test_manifest_coverage_order() -> None:
    with pytest.raises(ValidationError, match="coverage"):
        manifest(coverage_end=datetime(2026, 11, 1, tzinfo=UTC))


def test_manifest_unknown_field_rejected() -> None:
    with pytest.raises(ValidationError):
        manifest(extra="x")


def test_manifest_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="missing"):
        read_manifest(tmp_path)


def test_manifest_timestamps_normalised_to_utc() -> None:
    plus2 = datetime(2026, 11, 16, 2, tzinfo=timezone(timedelta(hours=2)))
    created = manifest(created_at=plus2).created_at
    assert created.tzinfo == UTC
    assert created == datetime(2026, 11, 16, tzinfo=UTC)
