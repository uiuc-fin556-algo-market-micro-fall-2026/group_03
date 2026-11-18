"""Operator actions through control.sqlite (phase 5e): the worker applies them at the replay clock,
also while paused, records each result, and re-applies the ones a crash lost."""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_worker import prepare, spec, start, status, wait_for  # noqa: E402

from harness.core.models import Event  # noqa: E402
from harness.runtime.operator import Applied  # noqa: E402
from harness.runtime.worker import WorkerControl  # noqa: E402
from harness.store import RunStore  # noqa: E402
from harness.store.control import ControlStore, Result, Status  # noqa: E402

T = datetime(2026, 11, 18, 12, tzinfo=UTC)


def test_actions_are_applied_while_paused_and_their_results_recorded(tmp_path: Path) -> None:
    run_dir = prepare(tmp_path, spec("op1", start_paused=True))
    c = ControlStore(run_dir / "control.sqlite")
    t, out = start(run_dir)
    wait_for(lambda: c.status() is not None and status(c).state == "paused")
    ok = c.add_command("operator", action={"action": "budget", "per_day": 300_000, "reason": "r"})
    high = c.add_command(
        "operator", action={"action": "budget", "per_day": 9_000_000, "reason": "r"}
    )
    bad = c.add_command("operator", action={"action": "grant_tool", "tool": "submit_plan"})
    wait_for(lambda: len(c.results()) == 3)
    res = {r.seq: r for r in c.results()}
    assert res[ok.seq].status == "applied" and res[ok.seq].event_id == "evt_operator_0001"
    assert res[ok.seq].clock == datetime(2026, 11, 3, 6, tzinfo=UTC)  # the clock reached
    assert res[ok.seq].details["budget"]["per_day"] == 300_000
    assert (
        res[high.seq].status == "rejected"
        and "above the scenario's limit" in (res[high.seq].errors[0])
    )
    assert res[bad.seq].status == "rejected" and res[bad.seq].event_id is None  # not an action
    assert status(c).state == "paused"  # applying does not move the clock
    with RunStore.open(run_dir / "store.sqlite", scenario_id="", readonly=True) as s:
        e = s.objects.get("evt_operator_0001")
        assert isinstance(e, Event) and e.payload["operator"]["per_day"] == 300_000
        assert s.objects.get("evt_operator_0002") is None
    c.add_command("stop")
    t.join(60)
    assert out == ["stopped"]
    c.close()


class FakeApplier:
    def __init__(self, known: set[str]) -> None:
        self.known = known
        self.applied: list[int] = []

    def has_event(self, event_id: str) -> bool:
        return event_id in self.known

    async def apply(self, seq: int, a: Any, at: datetime) -> Applied:
        self.applied.append(seq)
        return Applied("applied", (), f"evt_operator_{seq:04d}")


def test_a_relaunch_requeues_actions_whose_event_a_crash_lost(tmp_path: Path) -> None:
    c = ControlStore(tmp_path / "control.sqlite")
    act = {"action": "budget", "per_day": 300_000, "reason": "r"}
    kept = c.add_command("operator", action=act)  # applied, event in the store
    lost = c.add_command("operator", action=act)  # applied, event lost with the day
    unanswered = c.add_command("operator", action=act)  # handled, no result (crash)
    rejected = c.add_command("operator", action=act)  # rejected: nothing to redo
    later = c.add_command("operator", action=act)  # not handled yet
    for cmd, st in ((kept, "applied"), (lost, "applied"), (rejected, "rejected")):
        c.add_result(
            Result(
                seq=cmd.seq,
                status=st,  # type: ignore[arg-type]
                event_id=f"evt_operator_{cmd.seq:04d}" if st == "applied" else None,
                created_at=T,
            )
        )
    c.write_status(Status(state="running", last_command=rejected.seq, created_at=T))
    wc = WorkerControl(c, spec("op2"))
    wc.poll()  # reads `later`
    applier = FakeApplier({f"evt_operator_{kept.seq:04d}"})
    wc.bind_operator(applier)  # type: ignore[arg-type]
    asyncio.run(wc.apply_operator(datetime(2026, 11, 4, 1, tzinfo=UTC)))
    assert applier.applied == [lost.seq, unanswered.seq, later.seq]
    c.close()


def test_an_operator_command_needs_an_action_and_only_it(tmp_path: Path) -> None:
    c = ControlStore(tmp_path / "control.sqlite")
    with pytest.raises(ValueError):
        c.add_command("operator")
    with pytest.raises(ValueError):
        c.add_command("pause", action={"action": "budget"})
    c.close()
