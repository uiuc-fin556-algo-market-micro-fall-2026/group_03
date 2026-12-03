"""What the runtime hands every tool call. Agents never see or set any of it directly."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from harness.core.budget import BudgetMeter
from harness.core.clock import Clock
from harness.core.scenario_config import AnalysisSettings, ResearchSettings
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.store import RunStore


@dataclass(frozen=True)
class ToolContext:
    """One agent instance's view of the run.

    ``as_of`` is injected by the runtime and is the latest time any tool may read (rule 2).
    ``agent_id`` names the role instance (e.g. ``"impact_analyst#2"``) and is written as
    ``created_by`` on the claims and estimates it produces. ``clock`` supplies ``created_at``.
    """

    as_of: datetime
    run_id: str
    scenario_id: str
    agent_id: str
    data: DataSource
    store: RunStore
    budget: BudgetMeter
    clock: Clock
    analysis: AnalysisSettings = field(default_factory=AnalysisSettings)  # analysis tools (4a)
    research: ResearchSettings = field(default_factory=ResearchSettings)  # 7c v2: exposure rules

    def __post_init__(self) -> None:
        object.__setattr__(self, "as_of", ensure_utc(self.as_of))
        for name in ("run_id", "scenario_id", "agent_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must not be empty")
