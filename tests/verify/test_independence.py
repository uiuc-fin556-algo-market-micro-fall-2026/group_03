"""The independent double estimate cannot see the first analyst's work (phase-4.md §4d; user
request): not its estimate, rationale or claims, not the current forecast, the changelog or the
report. Checked on what the model is actually sent and on what its tools return.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from test_panel import RUN_ID, cfg, reply
from verify_samples import AS_OF, DATA, OUTCOME, T0, TARGET, claim, docs, estimate

from harness.agents.setup import SetupResult, set_up
from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import Budget, Forecast
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse
from harness.store import ChangelogRecord, RunStore, TargetChange
from harness.tools import default_registry
from harness.tools.context import ToolContext
from harness.verify.judges import run_double_estimate

SECRET_RATIONALE = "FIRST-ANALYST-CHAIN: the plant closes, so revenue falls"
FORECAST_MEAN = -0.0421


@pytest.fixture
def first_work(tmp_path: Path) -> Iterator[tuple[RunStore, SetupResult, Any]]:
    store = RunStore.open(tmp_path / "s.sqlite", scenario_id="scn_mini_synthetic")
    try:
        setup = set_up(cfg(), data=DATA, store=store.objects, as_of=T0)
        d = docs(3)
        shared = claim(1, d[0])  # a stance researcher's claim: shared evidence
        own = claim(1, d[1], by="impact_analyst#1", text="the first analyst's own claim")
        for c in (shared, own):
            store.objects.put(c)
        first = estimate(claim_ids=[shared.id, own.id], rationale=SECRET_RATIONALE)
        store.objects.put(first)
        store.objects.put(
            Forecast(
                id=f"fct_{TARGET}",
                created_at=T0,
                scenario_id="scn_mini_synthetic",
                as_of=T0,
                target_id=TARGET,
                status="estimated",
                mean=FORECAST_MEAN,
                ci_low=-0.08,
                ci_high=0.0,
                ci_level=0.8,
                input_estimate_ids=[first.id],
            )
        )
        store.logs.log_changelog(
            ChangelogRecord(
                id="chg_evt_x",
                run_id=RUN_ID,
                scenario_id="scn_mini_synthetic",
                event_id="evt_x",
                trigger={"kind": "heartbeat"},
                changes=[
                    TargetChange(
                        target_id=TARGET,
                        forecast_id=f"fct_{TARGET}",
                        from_version=None,
                        to_version=1,
                        kind="initial",
                        new={"mean": FORECAST_MEAN},
                    )
                ],
                material=False,
                what_changed="CHANGELOG-TEXT moved",
                why="CHANGELOG-WHY",
                written_by="code",
                created_at=T0,
            )
        )
        yield store, setup, (shared, own, first)
    finally:
        store.close()


class Probe:
    """An independent analyst that tries to look at everything, then declares a null."""

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    def __call__(self, req: LLMRequest) -> LLMResponse:
        self.requests.append(req)
        step = req.metadata["step"]
        if step == 1:
            return reply(("query_claims", {}))
        if step == 2:
            return reply(
                (
                    "declare_no_effect",
                    {
                        "outcome_id": OUTCOME,
                        "target_id": TARGET,
                        "horizon_days": 1,
                        "claim_ids": ["clm_stance_researcher-1_001"],
                        "reason": "no sourced mechanism",
                    },
                )
            )
        return reply(("declare_done", {"summary": "done"}))


def run_probe(store: RunStore, setup: SetupResult) -> tuple[Probe, Any]:
    probe = Probe()
    view = store.objects.as_of(AS_OF)
    first = view.get(f"est_impact_analyst-1_{OUTCOME}_{TARGET}")

    def ctx(agent_id: str) -> ToolContext:
        return ToolContext(
            as_of=AS_OF,
            run_id=RUN_ID,
            scenario_id="scn_mini_synthetic",
            agent_id=agent_id,
            data=DATA,
            store=store,
            budget=BudgetMeter(Budget()),
            clock=ReplayClock(start=AS_OF, end=AS_OF + timedelta(seconds=1)),
        )

    res = run_double_estimate(
        cfg(),
        setup,
        first,  # type: ignore[arg-type]
        view=view,
        llm=FakeLLM(probe),
        registry=default_registry(),
        new_ctx=ctx,
        agent_id="independent_analyst#1",
        max_role_tokens=None,
    )
    return probe, res


def test_its_prompt_holds_no_trace_of_the_first_work(first_work) -> None:  # type: ignore[no-untyped-def]
    store, setup, (shared, own, first) = first_work
    probe, _ = run_probe(store, setup)
    system = probe.requests[0].system
    for secret in (
        first.id,
        SECRET_RATIONALE,
        own.id,
        f"fct_{TARGET}",
        str(FORECAST_MEAN),
        "CHANGELOG",
    ):
        assert secret not in system, secret
    assert TARGET in system and OUTCOME in system  # it does know its cell


def test_its_tools_exclude_the_sibling_trail_forecasts_changelog_and_report(first_work) -> None:  # type: ignore[no-untyped-def]
    store, setup, _ = first_work
    probe, _ = run_probe(store, setup)
    offered = {t.name for t in probe.requests[0].tools or []}
    assert "read_sibling_trail" not in offered
    assert not offered & {
        "submit_report",
        "submit_changelog",
        "submit_verdict",
        "report_to_orchestrator",
    }
    # it is not offered, and the tool layer refuses it even if asked for by name
    ctx = ToolContext(
        as_of=AS_OF,
        run_id=RUN_ID,
        scenario_id="scn_mini_synthetic",
        agent_id="independent_analyst#1",
        data=DATA,
        store=store,
        budget=BudgetMeter(Budget()),
        clock=ReplayClock(start=AS_OF, end=AS_OF),
    )
    res = default_registry().call("independent_analyst", "read_sibling_trail", {}, ctx)
    assert not res.ok and res.error is not None and res.error.code == "permission_denied"


def test_query_claims_shows_shared_evidence_only(first_work) -> None:  # type: ignore[no-untyped-def]
    store, setup, (shared, own, first) = first_work
    probe, _ = run_probe(store, setup)
    [q] = [
        c
        for c in store.logs.tool_calls(run_id=RUN_ID, agent_id="independent_analyst#1")
        if c.tool == "query_claims"
    ]
    ids = {c["claim_id"] for c in (q.result or {})["claims"]}
    assert shared.id in ids and own.id not in ids


def test_nothing_it_was_sent_mentions_the_first_work(first_work) -> None:  # type: ignore[no-untyped-def]
    store, setup, (shared, own, first) = first_work
    probe, res = run_probe(store, setup)
    sent = json.dumps([r.model_dump(mode="json") for r in probe.requests])
    for secret in (first.id, SECRET_RATIONALE, own.id, f"fct_{TARGET}", "CHANGELOG"):
        assert secret not in sent, secret
    assert res.status == "ok" and res.estimate is not None
    assert res.estimate.created_by == "independent_analyst#1"


def test_an_analyst_revising_cannot_see_the_independent_estimate(first_work) -> None:  # type: ignore[no-untyped-def]
    store, setup, _ = first_work
    run_probe(store, setup)
    from harness.tools.knowledge import SiblingTrailIn, read_sibling_trail

    ctx = ToolContext(
        as_of=AS_OF,
        run_id=RUN_ID,
        scenario_id="scn_mini_synthetic",
        agent_id="impact_analyst#1",
        data=DATA,
        store=store,
        budget=BudgetMeter(Budget()),
        clock=ReplayClock(start=AS_OF, end=AS_OF),
    )
    out = read_sibling_trail(SiblingTrailIn(), ctx, AS_OF)
    assert all(not (e.created_by or "").startswith("independent_analyst") for e in out.estimates)
