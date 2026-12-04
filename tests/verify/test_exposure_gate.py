"""7c v2: the exposure_basis gate, and the reviewer sees exposure facts only when there are any."""

from __future__ import annotations

from datetime import timedelta

from verify_samples import AS_OF, DATA, estimate

from harness.core.models import Claim, ExposureFact
from harness.core.scenario_config import AnalysisSettings, ResearchSettings
from harness.store import RunStore
from harness.verify import gates
from harness.verify.judges import review_context

AN, ON, OFF = AnalysisSettings(), ResearchSettings(exposure_reasoning=True), ResearchSettings()
BG = ExposureFact(kind="model_background", text="Most of its revenue comes from that activity.")


def _gate(store: RunStore, research: ResearchSettings = ON, **kw: object):  # type: ignore[no-untyped-def]
    est = estimate(store, sd=0.05, exposure_basis=[BG], **kw)
    return gates.exposure_basis(store.objects.as_of(AS_OF), DATA, est, AS_OF, AN, research)


def test_passes_with_a_sourced_claim_and_a_wide_interval(
    store: RunStore, claims: list[Claim]
) -> None:
    assert _gate(store).status == "pass"


def test_fails_when_the_scenario_does_not_allow_it(store: RunStore, claims: list[Claim]) -> None:
    r = _gate(store, OFF)
    assert r.status == "fail" and "not enabled" in r.reasons[0]


def test_fails_under_the_floor(store: RunStore, claims: list[Claim]) -> None:
    r = gates.exposure_basis(
        store.objects.as_of(AS_OF),
        DATA,
        estimate(store, mean=-0.03, sd=0.035, exposure_basis=[BG]),
        AS_OF,
        AN,
        ON,
    )
    assert r.status == "fail" and "floor" in r.reasons[0]  # floor max(0.04, 0.03)


def test_fails_without_a_visible_claim_and_on_a_later_date(store: RunStore) -> None:
    late = ExposureFact(kind="model_background", text=f"It changed in {AS_OF.year + 1}.")
    est = estimate(store, sd=0.05, exposure_basis=[late])
    r = gates.exposure_basis(store.objects.as_of(AS_OF), DATA, est, AS_OF, AN, ON)
    assert r.status == "fail"
    assert any("sourced claim" in x for x in r.reasons)
    assert any("later time" in x for x in r.reasons)


def test_fails_on_a_missing_entity_record(store: RunStore, claims: list[Claim]) -> None:
    bad = ExposureFact(kind="entity_record", text="Its record says so.", entity_id="CO_NOPE")
    est = estimate(store, sd=0.05, exposure_basis=[bad])
    r = gates.exposure_basis(store.objects.as_of(AS_OF), DATA, est, AS_OF, AN, ON)
    assert r.status == "fail" and "no entity record" in r.reasons[0]


def test_review_context_shows_facts_only_when_present(store: RunStore, claims: list[Claim]) -> None:
    view = store.objects.as_of(AS_OF)
    plain = review_context(view, estimate(store), [], [], AS_OF)
    assert "exposure_basis" not in plain
    with_fact = review_context(
        view,
        estimate(store, version=2, sd=0.05, exposure_basis=[BG]),
        [],
        [],
        AS_OF + timedelta(hours=3),
    )
    assert "exposure_basis" in with_fact and "model_background" in with_fact


# ------------------------------------------------------------------ the veto (7c v2)


def test_fails_when_prices_contradict_it(store: RunStore, claims: list[Claim]) -> None:
    from verify_samples import evidence

    from harness.store.logs import ToolCallRecord

    est = estimate(store, mean=-0.03, sd=0.05, exposure_basis=[BG])
    view = store.objects.as_of(AS_OF)
    assert gates.exposure_basis(view, DATA, est, AS_OF, AN, ON).status == "pass"
    flat = ToolCallRecord(
        run_id="r",
        role="impact_analyst",
        agent_id="impact_analyst#1",
        tool="event_study",
        result_summary="event study",
        result={"ticker": "SYN_ENRG", "p_value": 0.87},
        ok=True,
        latency_ms=1.0,
        as_of=est.created_at,
        created_at=est.created_at,
    )
    r = gates.exposure_basis(view, DATA, est, AS_OF, AN, ON, [flat])
    assert r.status == "fail" and "shows no reaction" in r.reasons[0]
    store.objects.put(  # opening-pass evidence: gap in [-0.0096, 0.0296]; -0.03 is outside
        evidence(
            passed=False,
            move_past_threshold=False,
            move_condition_waived=True,
            beta=0.01,
            se=0.01,
            p_value=0.3,
        )
    )
    r = gates.exposure_basis(store.objects.as_of(AS_OF), DATA, est, AS_OF, AN, ON)
    assert r.status == "fail" and "opening market evidence" in r.reasons[0]
