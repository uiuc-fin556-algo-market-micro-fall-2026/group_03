"""UTC helpers: naive datetimes are an error, aware ones are normalised to UTC."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import BaseModel, ValidationError

from harness.core.timeutils import UtcDatetime, ensure_utc


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        ensure_utc(datetime(2026, 11, 3, 12, 0))


def test_non_utc_offset_converted_to_utc() -> None:
    plus_two = timezone(timedelta(hours=2))
    out = ensure_utc(datetime(2026, 11, 3, 14, 0, tzinfo=plus_two))
    assert out == datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
    assert out.tzinfo is UTC


def test_utc_returned_unchanged() -> None:
    dt = datetime(2026, 11, 3, 12, 0, 0, 123456, tzinfo=UTC)
    assert ensure_utc(dt) == dt
    assert ensure_utc(dt).tzinfo is UTC


def test_non_datetime_rejected() -> None:
    with pytest.raises(TypeError):
        ensure_utc("2026-11-03T12:00:00Z")  # type: ignore[arg-type]


class _M(BaseModel):
    ts: UtcDatetime


def test_field_type_rejects_naive() -> None:
    with pytest.raises(ValidationError, match="naive"):
        _M(ts=datetime(2026, 11, 3))


def test_field_type_parses_and_normalises_json() -> None:
    m = _M.model_validate_json('{"ts": "2026-11-03T14:00:00+02:00"}')
    assert m.ts == datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
    assert m.ts.tzinfo is UTC


def test_field_type_rejects_naive_json() -> None:
    with pytest.raises(ValidationError, match="naive"):
        _M.model_validate_json('{"ts": "2026-11-03T12:00:00"}')
