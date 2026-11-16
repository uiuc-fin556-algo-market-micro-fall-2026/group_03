"""Replay clock: deterministic, monotonic, bounded; WallClock is aware UTC."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from harness.core import clock as clock_module
from harness.core.clock import Clock, ClockError, ReplayClock, WallClock

START = datetime(2026, 10, 1, tzinfo=UTC)
END = datetime(2026, 10, 2, tzinfo=UTC)


def make_clock() -> ReplayClock:
    return ReplayClock(START, END)


# ------------------------------------------------------------------ construction


def test_starts_at_start() -> None:
    c = make_clock()
    assert c.now() == START
    assert c.start == START and c.end == END


def test_start_after_end_rejected() -> None:
    with pytest.raises(ClockError):
        ReplayClock(END, START)


def test_start_equal_end_allowed() -> None:
    c = ReplayClock(START, START)
    assert list(c.iter_steps(timedelta(hours=1))) == [START]


def test_naive_bounds_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        ReplayClock(datetime(2026, 10, 1), END)
    with pytest.raises(ValueError, match="naive"):
        ReplayClock(START, datetime(2026, 10, 2))


def test_non_utc_bounds_normalised() -> None:
    plus_two = timezone(timedelta(hours=2))
    c = ReplayClock(datetime(2026, 10, 1, 2, 0, tzinfo=plus_two), END)
    assert c.now() == START
    assert c.now().tzinfo is UTC


def test_satisfies_clock_protocol() -> None:
    assert isinstance(make_clock(), Clock)
    assert isinstance(WallClock(), Clock)


# ------------------------------------------------------------------ advance_to


def test_advance_to_moves_forward() -> None:
    c = make_clock()
    t = START + timedelta(hours=3)
    c.advance_to(t)
    assert c.now() == t


def test_advance_to_same_time_is_noop() -> None:
    c = make_clock()
    c.advance_to(START)
    assert c.now() == START


def test_advance_to_end_allowed() -> None:
    c = make_clock()
    c.advance_to(END)
    assert c.now() == END


def test_refuses_going_backwards() -> None:
    c = make_clock()
    c.advance_to(START + timedelta(hours=2))
    with pytest.raises(ClockError, match="backwards"):
        c.advance_to(START + timedelta(hours=1))
    assert c.now() == START + timedelta(hours=2)


def test_refuses_past_end() -> None:
    c = make_clock()
    with pytest.raises(ClockError, match="end"):
        c.advance_to(END + timedelta(microseconds=1))
    assert c.now() == START


def test_advance_to_naive_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        make_clock().advance_to(datetime(2026, 10, 1, 5))


# ------------------------------------------------------------------ step


def test_step_moves_by_delta() -> None:
    c = make_clock()
    c.step(timedelta(minutes=15))
    c.step(timedelta(minutes=15))
    assert c.now() == START + timedelta(minutes=30)


@pytest.mark.parametrize("delta", [timedelta(0), timedelta(seconds=-1)])
def test_step_requires_positive_delta(delta: timedelta) -> None:
    with pytest.raises(ClockError, match="positive"):
        make_clock().step(delta)


def test_step_refuses_past_end() -> None:
    c = make_clock()
    c.advance_to(END - timedelta(minutes=10))
    with pytest.raises(ClockError, match="end"):
        c.step(timedelta(minutes=11))
    assert c.now() == END - timedelta(minutes=10)


# ------------------------------------------------------------------ iter_steps


def test_iter_steps_exact_division() -> None:
    times = list(make_clock().iter_steps(timedelta(hours=6)))
    assert times == [START + timedelta(hours=h) for h in (0, 6, 12, 18, 24)]


def test_iter_steps_partial_last_step_lands_on_end() -> None:
    times = list(make_clock().iter_steps(timedelta(hours=7)))
    assert times == [START + timedelta(hours=h) for h in (0, 7, 14, 21)] + [END]


def test_iter_steps_advances_the_clock() -> None:
    c = make_clock()
    seen = []
    for t in c.iter_steps(timedelta(hours=12)):
        assert c.now() == t
        seen.append(t)
    assert c.now() == END
    assert len(seen) == 3


def test_iter_steps_starts_from_current_time() -> None:
    c = make_clock()
    c.advance_to(START + timedelta(hours=20))
    assert list(c.iter_steps(timedelta(hours=2))) == [
        START + timedelta(hours=20),
        START + timedelta(hours=22),
        END,
    ]


@pytest.mark.parametrize("delta", [timedelta(0), timedelta(hours=-1)])
def test_iter_steps_requires_positive_delta(delta: timedelta) -> None:
    with pytest.raises(ClockError, match="positive"):
        next(make_clock().iter_steps(delta))


@given(st.integers(min_value=1, max_value=48 * 60))
def test_iter_steps_covers_range_exactly(minutes: int) -> None:
    delta = timedelta(minutes=minutes)
    times = list(make_clock().iter_steps(delta))
    assert times[0] == START
    assert times[-1] == END
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert all(timedelta(0) < g <= delta for g in gaps)
    assert all(g == delta for g in gaps[:-1])  # only the last step may be shorter
    span = END - START
    expected = span // delta + (1 if span % delta else 0) + 1
    assert len(times) == expected


# ------------------------------------------------------------------ determinism


@given(st.lists(st.integers(min_value=-3600, max_value=3 * 3600), max_size=30))
def test_monotonic_under_random_moves(offsets: list[int]) -> None:
    c = make_clock()
    previous = c.now()
    for seconds in offsets:
        target = c.now() + timedelta(seconds=seconds)
        with contextlib.suppress(ClockError):
            c.advance_to(target)
        assert c.now() >= previous
        assert START <= c.now() <= END
        previous = c.now()


def test_replay_clock_never_reads_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class _NoWallClock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            raise AssertionError("ReplayClock read the wall clock")

        @classmethod
        def utcnow(cls) -> datetime:  # type: ignore[override]
            raise AssertionError("ReplayClock read the wall clock")

    monkeypatch.setattr(clock_module, "datetime", _NoWallClock)
    c = make_clock()
    c.step(timedelta(hours=1))
    c.advance_to(START + timedelta(hours=2))
    assert list(c.iter_steps(timedelta(hours=11)))[-1] == END


def test_two_replays_are_identical() -> None:
    a = list(make_clock().iter_steps(timedelta(minutes=37)))
    b = list(make_clock().iter_steps(timedelta(minutes=37)))
    assert a == b


# ------------------------------------------------------------------ WallClock


def test_wall_clock_is_aware_utc() -> None:
    now = WallClock().now()
    assert now.tzinfo is UTC
    assert abs(datetime.now(UTC) - now) < timedelta(seconds=5)
