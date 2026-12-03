"""UTC timestamp helpers shared by the core objects and the clock.

All timestamps in the harness are timezone-aware UTC (CLAUDE.md rule 2). A naive
datetime is always an error; an aware datetime in another zone is converted to UTC.
"""

from __future__ import annotations

import re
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


_MONTHS = {
    m: i
    for i, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for m in names
}
_ISO = re.compile(r"\b(\d{4})-(\d{1,2})(?:-(\d{1,2}))?\b")
_NAMED = re.compile(
    r"\b("
    + "|".join(sorted(_MONTHS, key=len, reverse=True))
    + r")\.?\s+(?:(\d{1,2})(?:st|nd|rd|th)?,?\s+)?(\d{4})\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"\b(1[89]\d{2}|2\d{3})\b")


def later_dates(text: str, as_of: datetime) -> list[str]:
    """Dates written in ``text`` whose period starts after ``as_of`` (a month or year counts from
    its first day). A plain check that a stated background fact names no later time; it reads
    ISO dates, "Month [day,] year" and bare years."""
    as_of = ensure_utc(as_of)
    found: list[str] = []
    spans: list[tuple[int, int]] = []

    def later(y: int, m: int = 1, d: int = 1) -> bool:
        try:
            return datetime(y, m, d, tzinfo=UTC) > as_of
        except ValueError:
            return False

    for match in _ISO.finditer(text):
        y, m, d = int(match[1]), int(match[2]), int(match[3] or 1)
        spans.append(match.span())
        if later(y, m, d):
            found.append(match[0])
    for match in _NAMED.finditer(text):
        spans.append(match.span())
        y, m, d = int(match[3]), _MONTHS[match[1].lower()], int(match[2] or 1)
        if later(y, m, d):
            found.append(match[0])
    for match in _YEAR.finditer(text):
        if any(a <= match.start() < b for a, b in spans):
            continue
        if later(int(match[1])):
            found.append(match[0])
    return found
