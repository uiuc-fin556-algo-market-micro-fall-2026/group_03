"""Clocks. All harness code asks a Clock for the time, never the OS directly.

``ReplayClock`` is fully deterministic: it holds a cursor between ``start`` and ``end``,
only moves forward, and never reads the wall clock. ``WallClock`` is the thin live version.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable

from harness.core.timeutils import ensure_utc


class ClockError(ValueError):
    """An illegal clock move: backwards, past the end, or a non-positive step."""


@runtime_checkable
class Clock(Protocol):
    def now(self) -> datetime:
        """Current time, timezone-aware UTC."""
        ...


class ReplayClock:
    """A deterministic clock over the closed range ``[start, end]``, starting at ``start``."""

    def __init__(self, start: datetime, end: datetime) -> None:
        start, end = ensure_utc(start), ensure_utc(end)
        if start > end:
            raise ClockError(f"start {start.isoformat()} is after end {end.isoformat()}")
        self._start = start
        self._end = end
        self._now = start

    @property
    def start(self) -> datetime:
        return self._start

    @property
    def end(self) -> datetime:
        return self._end

    def now(self) -> datetime:
        return self._now

    def advance_to(self, t: datetime) -> None:
        """Move to ``t``. Same time is a no-op; earlier than now or later than end is an error."""
        t = ensure_utc(t)
        if t < self._now:
            raise ClockError(
                f"cannot go backwards: {t.isoformat()} is before now {self._now.isoformat()}"
            )
        if t > self._end:
            raise ClockError(f"{t.isoformat()} is past end {self._end.isoformat()}")
        self._now = t

    def step(self, delta: timedelta) -> None:
        """Move forward by ``delta`` (must be positive and must not pass ``end``)."""
        _check_positive(delta)
        self.advance_to(self._now + delta)

    def iter_steps(self, delta: timedelta) -> Iterator[datetime]:
        """Yield ``now()``, then each time after a ``delta`` step, ending exactly at ``end``.

        The clock advances as the generator is consumed.
        """
        _check_positive(delta)
        yield self._now
        while self._now < self._end:
            # ASSUMPTION: a partial last step is shortened to land on end; see docs/decisions.md.
            self.advance_to(min(self._now + delta, self._end))
            yield self._now

    def __repr__(self) -> str:
        return (
            f"ReplayClock(start={self._start.isoformat()}, end={self._end.isoformat()}, "
            f"now={self._now.isoformat()})"
        )


class WallClock:
    """The real time, for later live use. Not used in replays or tests of the harness."""

    def now(self) -> datetime:
        return datetime.now(UTC)


def _check_positive(delta: timedelta) -> None:
    if delta <= timedelta(0):
        raise ClockError(f"step must be positive, got {delta}")
