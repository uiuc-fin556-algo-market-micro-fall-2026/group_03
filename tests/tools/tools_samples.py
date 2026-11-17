"""Helpers for the tool-layer tests (imported by bare name, like tests/data/fixture.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import Budget
from harness.data.filestore import FileStoreAdapter
from harness.store import RunStore
from harness.tools.context import ToolContext

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_dataset"
SCENARIO_ID = "scn_test"
RUN_ID = "run_test"
# The mini dataset covers 2026-11-02T00:00Z .. 2026-11-04T21:00Z.
AS_OF = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
LATER = AS_OF + timedelta(days=1)
EARLIER = AS_OF - timedelta(hours=12)


def make_context(
    store: RunStore, *, agent_id: str = "stance_researcher#1", as_of: datetime = AS_OF
) -> ToolContext:
    clock = ReplayClock(start=as_of, end=as_of + timedelta(days=30))
    return ToolContext(
        as_of=as_of,
        run_id=RUN_ID,
        scenario_id=SCENARIO_ID,
        agent_id=agent_id,
        data=FileStoreAdapter(FIXTURE),
        store=store,
        budget=BudgetMeter(Budget()),
        clock=clock,
    )
