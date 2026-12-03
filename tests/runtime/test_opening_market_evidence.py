"""7c v2: research.opening_market_evidence runs the attributor's code step once per driver in the
opening pass (FakeLLM, mini fixture). The move condition is waived there only ("7c v2: the opening
pass waives the move condition"); the mini fixture has no history before the start, so its records
here are insufficient_data. The waiver itself is tested in tests/agents/test_attributor.py."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "runtime"))

from test_replay import RUN, START, config, replay  # noqa: E402

from harness.core.models import DriverMarket, MarketEvidence  # noqa: E402
from harness.store import RunStore  # noqa: E402


def _run(tmp: Path, on: bool) -> RunStore:
    cfg = config()
    cfg = replace(cfg, research=cfg.research.model_copy(update={"opening_market_evidence": on}))
    replay(tmp / "run", cfg=cfg, end=START + timedelta(hours=2))
    return RunStore.open(tmp / "run" / "store.sqlite", scenario_id=cfg.scenario.id)


def _at_start(store: RunStore) -> list[MarketEvidence]:
    view = store.objects.as_of(START)
    return [
        row
        for m in view.query(MarketEvidence)
        for row in view.history(m.id)
        if isinstance(row, MarketEvidence) and row.created_at == START
    ]


def test_on_writes_evidence_for_every_driver_at_the_start(tmp_path: Path) -> None:
    store = _run(tmp_path, True)
    try:
        rows = _at_start(store)
        drivers = {m.contract_id for m in store.objects.as_of(START).query(DriverMarket)}
        assert {r.contract_id for r in rows} == drivers
        assert all(r.status == "insufficient_data" and not r.move_past_threshold for r in rows)
        spawns = [
            d
            for d in store.logs.directives(run_id=RUN, kind="spawn")
            if d.directive.get("role") == "market_attributor" and d.source == "setup"
        ]
        assert len(spawns) == len(drivers)
        assert len({d.instance_id for d in spawns}) == len(drivers)
        # code only: nothing passed, so the attributor made no LLM call at the start
        calls = store.logs.llm_calls(run_id=RUN)
        assert not [c for c in calls if (c.role == "market_attributor" and c.created_at == START)]
    finally:
        store.close()


def test_off_writes_none(tmp_path: Path) -> None:
    store = _run(tmp_path, False)
    try:
        assert _at_start(store) == []
    finally:
        store.close()


def test_the_opening_run_asks_for_the_waiver_and_later_runs_do_not(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import harness.agents.attributor as attributor

    seen: list[tuple[datetime, bool]] = []
    real = attributor.attribute_driver

    def spy(ctx: Any, contract_id: str, *, opening: bool = False) -> list[MarketEvidence]:
        seen.append((ctx.as_of, opening))
        return real(ctx, contract_id, opening=opening)

    monkeypatch.setattr(attributor, "attribute_driver", spy)
    store = _run(tmp_path, True)
    store.close()
    assert seen and all(opening == (at == START) for at, opening in seen)
    assert any(at == START for at, _ in seen)
