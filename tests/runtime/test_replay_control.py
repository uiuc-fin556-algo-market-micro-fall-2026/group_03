"""The replay runner's step control hook (phase-5.md §5b): pause, step and stop between clock steps.

A control never writes to the run store, so a replay that was paused (here: yields to the event
loop many times at one step) ends in the same store, digest for digest, as one that was not.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))

from api_run import SCENARIO_ID, START, api_replay  # noqa: E402

from harness.core.models import Forecast  # noqa: E402
from harness.runtime.replay import ReplayStopped  # noqa: E402
from harness.store import RunStore  # noqa: E402

END = datetime(2026, 11, 3, 14, tzinfo=UTC)


class Recorder:
    """Records the steps it sees; waits at ``pause_at``; stops at ``stop_at``."""

    def __init__(self, pause_at: int | None = None, stop_at: int | None = None) -> None:
        self.before: list[tuple[datetime, datetime]] = []
        self.after: list[datetime] = []
        self.pause_at, self.stop_at = pause_at, stop_at

    async def before_step(self, prev: datetime, now: datetime) -> bool:
        self.before.append((prev, now))
        if len(self.before) == self.pause_at:
            for _ in range(50):
                await asyncio.sleep(0)  # a paused worker waits here, polling its commands
        return len(self.before) != self.stop_at

    def after_step(self, now: datetime) -> None:
        self.after.append(now)


def test_the_hook_sees_every_step_in_order(tmp_path: Path) -> None:
    rec = Recorder()
    api_replay(tmp_path / "r" / "run", end=END, control=rec)
    assert rec.before[0][0] == START and rec.before[-1][1] == END
    assert all(a[1] == b[0] for a, b in zip(rec.before, rec.before[1:], strict=False))
    assert rec.after == [now for _, now in rec.before]


def test_a_paused_replay_ends_in_the_same_store(tmp_path: Path) -> None:
    plain = api_replay(tmp_path / "a" / "run", end=END)
    paused = api_replay(tmp_path / "b" / "run", end=END, control=Recorder(pause_at=3))
    assert paused.digest == plain.digest


def test_stop_leaves_a_readable_unfinished_run(tmp_path: Path) -> None:
    rec = Recorder(stop_at=4)
    run_dir = tmp_path / "s" / "run"
    with pytest.raises(ReplayStopped):
        api_replay(run_dir, end=END, control=rec)
    assert len(rec.after) == 3  # the fourth step never ran
    manifest = json.loads((run_dir / "run_manifest.json").read_text())
    assert manifest["finished"] is False and manifest["digest"] is None
    with RunStore.open(run_dir / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        forecasts = s.objects.query(Forecast)
        assert forecasts and all(f.created_at <= rec.after[-1] for f in forecasts)
