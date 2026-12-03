"""7c v2: the verifier panel on an estimate that rests on a labelled exposure fact."""

from __future__ import annotations

from dataclasses import replace

from test_panel import EST_ID, EVENT, Judges, cfg, outcomes, put
from test_panel import world as world  # noqa: F401  (fixture)
from verify_samples import AS_OF, DATA, RUN_ID

from harness.core.budget import BudgetMeter
from harness.core.models import Budget, ExposureFact, Verification
from harness.llm.client import FakeLLM
from harness.tools import default_registry
from harness.verify.accepted import verification_id
from harness.verify.panel import VerifierPanel

BG = ExposureFact(kind="model_background", text="Most of its revenue comes from that activity.")


def _panel(world, judges: Judges) -> VerifierPanel:  # type: ignore[no-untyped-def]
    store, setup = world
    c = cfg()
    c = replace(c, research=c.research.model_copy(update={"exposure_reasoning": True}))
    return VerifierPanel(
        c,
        setup=lambda: setup,
        data=DATA,
        store=store,
        llm=FakeLLM(judges),
        budget=BudgetMeter(Budget(max_llm_calls_per_run=100)),
        registry=default_registry(exposure_reasoning=True),
        run_id=RUN_ID,
        rerun=None,
        llm_disabled=lambda: None,
    )


def test_a_wide_exposure_estimate_passes_the_gate_and_the_reviewer_sees_the_facts(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store, sd=0.05, exposure_basis=[BG])
    j = Judges(["pass"])
    _panel(world, j).review(AS_OF, EVENT)
    assert outcomes(store) == ["accepted"]
    [v] = store.objects.history(verification_id(EST_ID))
    assert isinstance(v, Verification)
    assert v.gate("exposure_basis").status == "pass"  # type: ignore[union-attr]
    [review] = [r for r in j.calls if r.metadata["agent_id"].startswith("reasoning_reviewer")]
    assert "## Exposure facts" in review.system and "model_background" in review.system


def test_an_exposure_estimate_under_the_floor_is_sent_back_before_any_llm_call(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store, mean=-0.03, sd=0.035, exposure_basis=[BG])  # floor max(0.04, 0.03)
    j = Judges(["pass"])
    _panel(world, j).review(AS_OF, EVENT)
    first = store.objects.history(verification_id(EST_ID))[0]
    assert isinstance(first, Verification) and first.outcome == "revise"
    assert first.gate("exposure_basis").status == "fail"  # type: ignore[union-attr]
    assert j.calls == []


def test_a_plain_estimate_gets_no_exposure_gate(world) -> None:  # type: ignore[no-untyped-def]
    store, _ = world
    put(store)
    _panel(world, Judges(["pass"])).review(AS_OF, EVENT)
    [v] = store.objects.history(verification_id(EST_ID))
    assert isinstance(v, Verification) and "exposure_basis" not in {g.gate for g in v.gates}
