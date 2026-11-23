"""The verifier panel (phase-4.md §4d): flow, revision loop, escalation, sampling, budget."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from verify_samples import AS_OF, DATA, OUTCOME, RUN_ID, T0, TARGET, claim, docs, estimate

from harness.agents.setup import SetupResult, set_up
from harness.core.budget import BudgetMeter
from harness.core.models import Budget, Event, ImpactEstimate, MarketEvidence, Verification
from harness.core.scenario_config import ScenarioConfig, VerifySettings, load_scenario
from harness.llm.client import FakeLLM, LLMRequest, LLMResponse, ToolCall, Usage
from harness.store import RunStore
from harness.tools import default_registry
from harness.verify.accepted import accepted_estimates, verification_id
from harness.verify.panel import RerunOutcome, VerifierPanel, sampled

SCENARIOS = Path(__file__).resolve().parents[1] / "fixtures" / "scenarios"
EVENT = Event(id="evt_test", created_at=AS_OF, kind="heartbeat", occurred_at=AS_OF)
EST_ID = f"est_impact_analyst-1_{OUTCOME}_{TARGET}"
ALL_CLAIMS = [f"clm_stance_researcher-1_{i:03d}" for i in (1, 2, 3)]  # new evidence for a change


def cfg(**verify: Any) -> ScenarioConfig:
    c = load_scenario(SCENARIOS / "mini_synthetic.yaml", created_at=T0)
    settings = VerifySettings(**({"enabled": True, "double_estimate_sample_rate": 0.0} | verify))
    return ScenarioConfig(**{**c.__dict__, "verify": settings})


_n = {"n": 0}


def reply(*calls: tuple[str, dict[str, Any]]) -> LLMResponse:
    out = []
    for name, args in calls:
        _n["n"] += 1
        out.append(ToolCall(id=f"c{_n['n']}", name=name, arguments=args))
    return LLMResponse(
        text=None, tool_calls=out, model="fake", usage=Usage(input_tokens=10, output_tokens=5)
    )


class Judges:
    """Scripted reviewer and independent analyst. Records every call by agent id."""

    def __init__(
        self,
        verdicts: list[str] | None = None,
        independent: dict[str, Any] | None = None,
        conflicting: list[str] | None = None,
    ) -> None:
        self.verdicts = list(verdicts or ["pass"])
        self.independent = independent
        self.conflicting = conflicting or []
        self.calls: list[LLMRequest] = []

    def __call__(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        agent = req.metadata["agent_id"]
        if agent.startswith("reasoning_reviewer"):
            v = self.verdicts.pop(0) if len(self.verdicts) > 1 else self.verdicts[0]
            args: dict[str, Any] = {"verdict": v, "conflicting_claim_ids": self.conflicting}
            if v == "revise":
                args["objections"] = ["the chain from the claims to the sign is not shown"]
            return reply(("submit_verdict", args))
        if agent.startswith("independent_analyst"):
            if req.metadata["step"] == 1 and self.independent is not None:
                return reply(("propose_estimate", self.independent))
            return reply(("declare_done", {"summary": "done"}))
        raise AssertionError(f"unexpected LLM call by {agent}")

    def by_role(self, role: str) -> int:
        return sum(1 for r in self.calls if r.metadata["agent_id"].startswith(role))


@pytest.fixture
def world(tmp_path: Path) -> Iterator[tuple[RunStore, SetupResult]]:
    store = RunStore.open(tmp_path / "s.sqlite", scenario_id="scn_mini_synthetic")
    try:
        setup = set_up(cfg(), data=DATA, store=store.objects, as_of=T0)
        for i, d in enumerate(docs(3)):
            store.objects.put(claim(i + 1, d))
        yield store, setup
    finally:
        store.close()


def panel(
    world: tuple[RunStore, SetupResult],
    judges: Judges | Callable[[LLMRequest], LLMResponse],
    *,
    budget: Budget | None = None,
    meter: BudgetMeter | None = None,
    rerun: Any = None,
    disabled: str | None = None,
    **verify: Any,
) -> VerifierPanel:
    store, setup = world
    return VerifierPanel(
        cfg(**verify),
        setup=lambda: setup,
        data=DATA,
        store=store,
        llm=FakeLLM(judges),
        budget=meter or BudgetMeter(budget or Budget(max_llm_calls_per_run=100)),
        registry=default_registry(),
        run_id=RUN_ID,
        rerun=rerun,
        llm_disabled=lambda: disabled,
    )


def put(store: RunStore, version: int = 1, **kw: Any) -> ImpactEstimate:
    e = estimate(version=version, **kw)
    store.objects.put(e)
    return e


def outcomes(store: RunStore) -> list[str]:
    return [
        v.outcome
        for v in store.objects.history(verification_id(EST_ID))
        if isinstance(v, Verification)
    ]


def fixing_rerun(store: RunStore, **fix: Any) -> Callable[..., RerunOutcome]:
    """A proposer that writes the next version with ``fix`` applied."""

    def rerun(
        est: ImpactEstimate, notes: list[str], at: datetime, event: Event, n: int
    ) -> RerunOutcome:
        assert est.created_by == "impact_analyst#1" and notes and "sent back" in notes[0]
        cur = store.objects.get(EST_ID)
        assert isinstance(cur, ImpactEstimate)
        store.objects.put(cur.next_version(created_at=T0 + timedelta(hours=1, minutes=n), **fix))
        return RerunOutcome("done", llm_calls=2)

    return rerun


# ------------------------------------------------------------------ code gates before LLM


def test_a_rationale_citing_a_missing_claim_is_sent_back_before_any_llm_call(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store, rationale="clm_impact_analyst-1_004 shows a fall")

    def no_llm(req: LLMRequest) -> LLMResponse:
        raise AssertionError("no judge may run when a code gate fails")

    p = panel(world, no_llm, max_revisions=0)
    p.review(AS_OF, EVENT)
    hist = store.objects.history(verification_id(EST_ID))
    assert [v.outcome for v in hist] == ["revise", "escalated"]  # no rerun possible here
    first = hist[0]
    assert isinstance(first, Verification)
    assert first.gate("rationale_ids").status == "fail"  # type: ignore[union-attr]
    assert first.gate("reasoning_review").status == "skipped"  # type: ignore[union-attr]
    assert first.llm_calls == 0
    assert len(store.logs.escalations(run_id=RUN_ID)) == 1


def test_a_clean_first_estimate_gets_one_review_call_and_is_accepted(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["pass"])
    res = panel(world, j).review(AS_OF, EVENT)
    assert outcomes(store) == ["accepted"]
    assert j.by_role("reasoning_reviewer") == 1 and j.by_role("independent_analyst") == 0
    assert res.llm_calls == 1
    acc = accepted_estimates(
        store.objects.as_of(AS_OF), store.objects.as_of(AS_OF).query(ImpactEstimate)
    )
    assert [e.id for e in acc.estimates] == [EST_ID]


def test_the_judges_are_told_the_reviews_time_not_the_setups(world) -> None:  # type: ignore[no-untyped-def]
    """Phase 5g: the setup ran at T0; a review at AS_OF tells both judges AS_OF."""
    store, setup = world
    assert setup.as_of == T0 < AS_OF
    put(store)
    indep = {
        "outcome_id": OUTCOME,
        "target_id": TARGET,
        "status": "estimated",
        "mean": -0.025,
        "sd": 0.03,
        "horizon_days": 1,
        "claim_ids": ["clm_stance_researcher-1_001"],
        "method": "own reading",
    }
    j = Judges(["pass"], independent=indep)
    panel(world, j, double_estimate_sample_rate=1.0).review(AS_OF, EVENT)
    assert j.by_role("reasoning_reviewer") == 1 and j.by_role("independent_analyst") >= 1
    for req in j.calls:
        assert f"Current time (as_of): {AS_OF.isoformat()}" in req.system
        assert T0.isoformat() not in req.system
    assert setup.as_of == T0  # the run's setup itself is unchanged


def test_nothing_is_reviewed_twice(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["pass"])
    p = panel(world, j)
    p.review(AS_OF, EVENT)
    p.review(AS_OF + timedelta(hours=1), EVENT)
    assert outcomes(store) == ["accepted"] and j.by_role("reasoning_reviewer") == 1


def test_a_change_below_the_threshold_needs_no_llm(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["pass"])
    p = panel(world, j)
    p.review(AS_OF, EVENT)
    put(store, version=2, mean=-0.03 + 0.2 * 0.03)  # 0.2 sd < 0.25
    p.review(AS_OF, EVENT)
    assert outcomes(store) == ["accepted", "accepted"]
    assert j.by_role("reasoning_reviewer") == 1
    last = store.objects.get(verification_id(EST_ID))
    assert isinstance(last, Verification) and last.change == "below_threshold"


# ------------------------------------------------------------------ revision loop and escalation


def test_revise_reruns_the_proposer_and_the_fixed_version_is_accepted(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["revise", "pass"])
    panel(
        world, j, rerun=fixing_rerun(store, rationale="clm_stance_researcher-1_001 says so")
    ).review(AS_OF, EVENT)
    hist = [
        v for v in store.objects.history(verification_id(EST_ID)) if isinstance(v, Verification)
    ]
    assert [(v.outcome, v.subject_version, v.revision) for v in hist] == [
        ("revise", 1, 0),
        ("accepted", 2, 1),
    ]
    assert hist[1].rerun_llm_calls == 2


def test_after_max_revisions_it_is_escalated_and_never_reaches_the_forecast(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["revise"])
    panel(world, j, rerun=fixing_rerun(store, method="tweaked"), max_revisions=1).review(
        AS_OF, EVENT
    )
    assert outcomes(store) == ["revise", "revise", "escalated"]
    last = store.objects.get(verification_id(EST_ID))
    assert isinstance(last, Verification) and "after 1 revision(s)" in last.reasons[-1]
    view = store.objects.as_of(AS_OF)
    acc = accepted_estimates(view, view.query(ImpactEstimate))
    assert acc.estimates == [] and [e.id for e in acc.escalated] == [EST_ID]
    assert len(store.logs.escalations(run_id=RUN_ID)) == 1


def test_the_same_gate_failing_three_times_in_a_row_escalates(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    panel(world, Judges(["revise"]), rerun=fixing_rerun(store, method="t"), max_revisions=5).review(
        AS_OF, EVENT
    )
    assert outcomes(store) == ["revise", "revise", "escalated"]
    last = store.objects.get(verification_id(EST_ID))
    assert isinstance(last, Verification)
    assert any("reasoning_review failed or flagged 3 reviews in a row" in r for r in last.reasons)


def test_a_proposer_that_writes_nothing_is_escalated(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["revise"])
    panel(world, j, rerun=lambda *a: RerunOutcome("done", 1)).review(AS_OF, EVENT)
    assert outcomes(store) == ["revise", "escalated"]


def test_the_same_gate_flagging_three_reviews_in_a_row_escalates(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    j = Judges(["pass"])
    p = panel(world, j)
    for v in (1, 2, 3):
        put(store, version=v, sd=0.005, mean=-0.03 + 0.0001 * v)  # narrower than min_prior_sd
        p.review(AS_OF, EVENT)
    assert outcomes(store) == ["accepted", "accepted", "escalated"]
    last = store.objects.get(verification_id(EST_ID))
    assert isinstance(last, Verification)
    assert last.gate("overconfidence").status == "flag"  # type: ignore[union-attr]
    assert any("3 reviews in a row" in r for r in last.reasons)


def test_a_large_change_is_escalated(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    j = Judges(["pass"])
    p = panel(world, j)
    put(store)
    p.review(AS_OF, EVENT)
    put(store, version=2, mean=-0.03 - 4 * 0.03, claim_ids=ALL_CLAIMS)
    p.review(AS_OF, EVENT)
    assert outcomes(store) == ["accepted", "escalated"]
    view = store.objects.as_of(AS_OF)
    acc = accepted_estimates(view, view.query(ImpactEstimate))
    assert [(e.id, e.version) for e in acc.estimates] == [(EST_ID, 1)]  # keeps the accepted one


def test_conflicting_high_confidence_claims_are_escalated(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    hi = [claim(10 + i, d, conf=0.9) for i, d in enumerate(docs(2))]
    for c in hi:
        store.objects.put(c)
    put(store, claim_ids=[c.id for c in hi], rationale=f"{hi[0].id} and {hi[1].id}")
    panel(world, Judges(["pass"], conflicting=[c.id for c in hi])).review(AS_OF, EVENT)
    assert outcomes(store) == ["escalated"]


# ------------------------------------------------------------------ double estimate


def test_the_double_estimate_agrees_and_its_estimate_stays_out_of_the_forecast(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    indep = {
        "outcome_id": OUTCOME,
        "target_id": TARGET,
        "status": "estimated",
        "mean": -0.025,
        "sd": 0.03,
        "horizon_days": 1,
        "claim_ids": ["clm_stance_researcher-1_001"],
        "method": "own reading",
    }
    j = Judges(["pass"], independent=indep)
    panel(world, j, double_estimate_sample_rate=1.0).review(AS_OF, EVENT)
    assert outcomes(store) == ["accepted"]
    v = store.objects.get(verification_id(EST_ID))
    assert isinstance(v, Verification) and v.double_estimate_sampled
    assert v.gate("double_estimate").status == "pass"  # type: ignore[union-attr]
    assert v.llm_calls == 1 + 2  # review + independent (propose, done)
    view = store.objects.as_of(AS_OF)
    acc = accepted_estimates(view, view.query(ImpactEstimate))
    assert [e.id for e in acc.estimates] == [EST_ID]


def test_a_disagreeing_double_estimate_is_escalated(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    indep = {
        "outcome_id": OUTCOME,
        "target_id": TARGET,
        "status": "estimated",
        "mean": 0.15,
        "sd": 0.02,
        "horizon_days": 1,
        "claim_ids": ["clm_stance_researcher-1_001"],
        "method": "own reading",
    }
    panel(world, Judges(["pass"], independent=indep), double_estimate_sample_rate=1.0).review(
        AS_OF, EVENT
    )
    assert outcomes(store) == ["escalated"]


def test_a_large_mean_change_is_always_double_checked(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    j = Judges(["pass"])
    p = panel(world, j, double_estimate_sample_rate=0.0, escalate_change=10.0)
    put(store)
    p.review(AS_OF, EVENT)
    put(store, version=2, mean=-0.03 - 1.5 * 0.03, claim_ids=ALL_CLAIMS)
    p.review(AS_OF, EVENT)
    v = store.objects.get(verification_id(EST_ID))
    assert isinstance(v, Verification) and v.double_estimate_sampled
    assert j.by_role("independent_analyst") >= 1


def test_sampling_is_repeatable_and_near_the_rate() -> None:
    ests = [estimate(version=v) for v in range(1, 2001)]
    draws = [sampled("scn_x", e, 0.2) for e in ests]
    assert draws == [sampled("scn_x", e, 0.2) for e in ests]
    assert 0.17 < sum(draws) / len(draws) < 0.23


# ------------------------------------------------------------------ budget: awaiting review


def test_an_exhausted_budget_leaves_the_change_awaiting_review_then_it_is_reviewed(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["pass"])
    spent = BudgetMeter(Budget(max_llm_calls_per_run=1))
    assert spent.try_acquire_call()  # the run's last call is gone
    panel(world, j, meter=spent).review(AS_OF, EVENT)
    assert outcomes(store) == ["awaiting_review"]
    view = store.objects.as_of(AS_OF)
    acc = accepted_estimates(view, view.query(ImpactEstimate))
    assert acc.estimates == [] and [e.id for e in acc.awaiting_review] == [EST_ID]
    panel(world, j).review(AS_OF + timedelta(hours=1), EVENT)  # budget back: reviewed again
    assert outcomes(store) == ["awaiting_review", "accepted"]


def test_disabled_llm_roles_leave_it_awaiting_review_without_calls(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    j = Judges(["pass"])
    panel(world, j, disabled="day budget used up").review(AS_OF, EVENT)
    assert outcomes(store) == ["awaiting_review"] and j.calls == []


# ------------------------------------------------------------------ market evidence


def mev(**kw: Any) -> MarketEvidence:
    from verify_samples import evidence

    return evidence(**kw)


def test_passed_market_evidence_is_reviewed_in_code(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    store.objects.put(mev())

    def no_llm(req: LLMRequest) -> LLMResponse:
        raise AssertionError("market evidence needs no LLM")

    panel(world, no_llm).review(AS_OF, EVENT)
    v = store.objects.get(verification_id(f"mev_{TARGET}_SENATE_D"))
    assert isinstance(v, Verification) and v.outcome == "accepted"
    assert {g.gate for g in v.gates} == {"point_in_time", "placebo"}


def test_market_evidence_whose_placebo_no_longer_clears_is_escalated(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    store.objects.put(mev(placebo_p=0.2))
    panel(world, Judges()).review(AS_OF, EVENT)
    v = store.objects.get(verification_id(f"mev_{TARGET}_SENATE_D"))
    assert isinstance(v, Verification) and v.outcome == "escalated"


def test_disabled_panel_reviews_nothing(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    p = panel(world, Judges(), enabled=False)
    assert p.review(AS_OF, EVENT).reviews == []
