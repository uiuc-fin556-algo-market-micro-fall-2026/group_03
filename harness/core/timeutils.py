"""UTC timestamp helpers shared by the core objects and the clock.

All timestamps in the harness are timezone-aware UTC (CLAUDE.md rule 2). A naive
datetime is always an error; an aware datetime in another zone is converted to UTC.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator


def ensure_utc(dt: datetime) -> datetime:
    """Return ``dt`` in UTC. ``ValueError`` if naive, ``TypeError`` if not a datetime."""
    if not isinstance(dt, datetime):
        raise TypeError(f"expected datetime, got {type(dt).__name__}")
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError(f"naive datetime not allowed (must be timezone-aware UTC): {dt!r}")
    return dt.astimezone(UTC)


UtcDatetime = Annotated[datetime, AfterValidator(ensure_utc)]
"""Pydantic field type: an aware datetime, normalised to UTC; naive values fail validation."""
