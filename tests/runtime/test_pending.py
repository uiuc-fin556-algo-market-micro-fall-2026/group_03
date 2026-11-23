"""Pending cells at the heartbeat (phase 5g), on the committed mini fixture.

An analyst of the opening pass fails (two LLM errors in a row: the in-run retry is used up), so
its cells are runtime placeholders. The next heartbeat researches them. A cell gets at most
``MAX_PENDING_RETRIES`` heartbeat attempts, then stays pending with "retries exhausted".
"""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "agents"))
sys.path.insert(0, str(ROOT / "tests" / "tools"))
sys.path.insert(0, str(ROOT / "tests" / "runtime"))

from scripted import ScriptedLLM  # noqa: E402
from test_replay import config, replay  # noqa: E402

from harness.core.models import Event, ImpactEstimate  # noqa: E402
from harness.core.scenario_config import ScenarioConfig  # noqa: E402
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse, LLMTimeoutError  # noqa: E402
from harness.runtime.pending import EXHAUSTED, MAX_PENDING_RETRIES, is_placeholder  # noqa: E402
from harness.store import RunStore  # noqa: E402

FAILING = "impact_analyst#2"


def cfg_12h() -> ScenarioConfig:
    """The mini scenario with a heartbeat every 12 hours (5 heartbeats in the replay window)."""
    c = config()
    rules = c.scenario.trigger_rules.model_copy(update={"heartbeat": timedelta(hours=12)})
    return replace(c, scenario=c.scenario.model_copy(update={"trigger_rules": rules}))


def failing_llm(fail_calls: int | None) -> tuple[FakeLLM, list[int]]:
    """The scripted roles; ``FAILING`` times out on its first ``fail_calls`` calls (None: all)."""
    roles = ScriptedLLM("mini_synthetic.yaml")
    count = [0]

    def answer(req: LLMRequest) -> LLMResponse:
        if req.metadata.get("agent_id") == FAILING:
            count[0] += 1
            if fail_calls is None or count[0] <= fail_calls:
                raise LLMTimeoutError("claude CLI timed out after 300s")
        return roles(req)

    return FakeLLM(answer), count


def open_store(run_dir: Path) -> RunStore:
    return RunStore.open(run_dir / "store.sqlite", scenario_id="scn_mini_synthetic")


def cells_of(store: RunStore) -> tuple[str, list[str]]:
    """The failing analyst's outcome and targets (from its adoption record)."""
    [rec] = [r for r in store.logs.directives(kind="spawn") if r.instance_id == FAILING]
    return rec.directive["outcome_id"], list(rec.directive["target_ids"])


def heartbeat_runs_of_failing(store: RunStore) -> list[str]:
    out = []
    for r in store.logs.directives(status="executed", instance_id=FAILING):
        ev = store.objects.get(r.event_id)
        if isinstance(ev, Event) and ev.kind == "heartbeat" and "run" in r.result:
            out.append(r.result["run"]["status"])
    return out


def test_the_next_heartbeat_researches_the_failed_cells(tmp_path: Path) -> None:
    llm, _ = failing_llm(fail_calls=2)  # the opening pass: an error and its retry
    result = replay(tmp_path / "run", cfg=cfg_12h(), llm=llm, edits=False)
    with open_store(result.run_dir) as store:
        outcome, targets = cells_of(store)
        opening = [
            r for r in store.logs.directives(instance_id=FAILING) if r.event_id == "evt_setup"
        ]
        assert opening and opening[0].result["run"]["status"] == "llm_error"
        # the opening pass wrote placeholders; the analyst later writes under the same ids
        for tgt in targets:
            first = store.objects.history(f"est_impact_analyst-2_{outcome}_{tgt}")[0]
            assert isinstance(first, ImpactEstimate) and is_placeholder(first)
            assert first.rationale is not None and "llm_error" in first.rationale
        # the first heartbeat reran the failing analyst for its cells, and it answered
        assert heartbeat_runs_of_failing(store)[:1] == ["done"]
        hb = [
            r
            for r in store.logs.directives(instance_id=FAILING)
            if r.event_id.startswith("evt_heartbeat_")
        ][0]
        assert hb.directive["reason"] == "heartbeat: research the pending cells"
        assert "No estimate yet" in hb.directive["notes"] and "llm_error" in hb.directive["notes"]
        written = [
            e
            for e in store.objects.query(ImpactEstimate, created_by=FAILING)
            if e.outcome_id == outcome
        ]
        assert sorted(e.target_id for e in written) == sorted(targets)
        assert {e.status for e in written} == {"no_detectable_effect"}
        # the cells are no longer pending: later heartbeats refresh as usual
        assert len(heartbeat_runs_of_failing(store)) == 1


def test_a_cell_gets_two_heartbeat_attempts_then_retries_are_exhausted(tmp_path: Path) -> None:
    llm, count = failing_llm(fail_calls=None)  # the analyst never answers
    result = replay(tmp_path / "run", cfg=cfg_12h(), llm=llm, edits=False)
    with open_store(result.run_dir) as store:
        outcome, targets = cells_of(store)
        runs = heartbeat_runs_of_failing(store)
        assert runs == ["llm_error"] * MAX_PENDING_RETRIES  # never a third heartbeat attempt
        assert count[0] == 2 * (1 + MAX_PENDING_RETRIES)  # each run: one call and one retry
        spawned = [
            r
            for r in store.logs.directives(kind="spawn", status="executed")
            if r.directive.get("outcome_id") == outcome and r.event_id != "evt_setup"
        ]
        assert spawned == []  # the live analyst was rerun; nothing else respawned for the cells
        for t in targets:
            [ph] = [
                e
                for e in store.objects.query(ImpactEstimate)
                if is_placeholder(e) and (e.outcome_id, e.target_id) == (outcome, t)
            ]
            assert ph.status == "pending" and ph.mean is None
            assert ph.rationale is not None and EXHAUSTED in ph.rationale
            assert ph.version == 2  # marked once, by the first heartbeat after the attempts
            assert "llm_error" in ph.rationale
        routes = [r for r in store.logs.routes() if r.event_id.startswith("evt_heartbeat_")]
        tagged = [r for r in routes if any(t.startswith("pending_cell:") for t in r.tags)]
        assert len(tagged) == MAX_PENDING_RETRIES
        assert len(routes) > len(tagged)  # later heartbeats left the cells alone
