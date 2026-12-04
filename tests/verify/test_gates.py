"""The verifier's code gates (phase-4.md §4d): each gate passes and fails."""

from __future__ import annotations

from datetime import timedelta

import pytest
from verify_samples import AS_OF, DATA, T0, claim, docs, estimate, evidence, price_ref

from harness.core.models import Claim
from harness.core.scenario_config import AnalysisSettings, VerifySettings
from harness.store import RunStore
from harness.verify import gates

SET, AN = VerifySettings(), AnalysisSettings()


def view(store: RunStore):  # type: ignore[no-untyped-def]
    return store.objects.as_of(AS_OF)


# ------------------------------------------------------------------ point in time


def test_point_in_time_passes_for_visible_evidence(store: RunStore, claims: list[Claim]) -> None:
    assert gates.point_in_time(view(store), estimate(store), AS_OF).status == "pass"


def test_point_in_time_fails_on_a_claim_written_later(store: RunStore, claims: list[Claim]) -> None:
    late = claim(9, docs(1)[0], created_at=AS_OF + timedelta(hours=1))
    store.objects.put(late)
    est = estimate(store, claim_ids=[late.id])
    r = gates.point_in_time(view(store), est, AS_OF)
    assert r.status == "fail" and "not visible" in r.reasons[0]


def test_point_in_time_fails_on_late_market_evidence(store: RunStore, claims: list[Claim]) -> None:
    late = evidence(created_at=AS_OF + timedelta(minutes=5), as_of=AS_OF + timedelta(minutes=5))
    r = gates.point_in_time(view(store), estimate(store), AS_OF, [late])
    assert r.status == "fail" and "after" in r.reasons[0]


# ------------------------------------------------------------------ source check


def test_source_check_passes(store: RunStore, claims: list[Claim]) -> None:
    assert gates.source_check(view(store), DATA, estimate(store), AS_OF).status == "pass"


def test_source_check_fails_on_a_missing_claim_and_a_bad_quote(
    store: RunStore, claims: list[Claim]
) -> None:
    bad = claim(8, docs(1)[0], quoted_span="words that are certainly not in the document")
    store.objects.put(bad)
    est = estimate(store, claim_ids=["clm_nobody_001", bad.id])
    r = gates.source_check(view(store), DATA, est, AS_OF)
    assert r.status == "fail"
    assert any("does not exist" in x for x in r.reasons)
    assert any("quoted span" in x for x in r.reasons)


# ------------------------------------------------------------------ ids in the rationale


def test_ids_in_a_rationale_are_extracted() -> None:
    text = "See clm_a-1_001, mev_tgt_X_C@v2 and doc_0007. Also est_b_out_y_tgt_z."
    assert gates.mentioned_ids(text) == [
        "clm_a-1_001",
        "mev_tgt_X_C@v2",
        "doc_0007",
        "est_b_out_y_tgt_z",
    ]


def test_rationale_ids_pass_when_every_id_exists_and_is_cited(
    store: RunStore, claims: list[Claim]
) -> None:
    assert gates.rationale_ids(view(store), DATA, estimate(store), AS_OF).status == "pass"


def test_a_rationale_citing_a_claim_that_does_not_exist_fails(
    store: RunStore, claims: list[Claim]
) -> None:
    """Phase 2's real run: the rationale named a claim id nobody wrote."""
    est = estimate(store, rationale="as clm_impact_analyst-1_004 shows, the effect is negative")
    r = gates.rationale_ids(view(store), DATA, est, AS_OF)
    assert r.status == "fail" and "does not exist" in r.reasons[0]


def test_a_claim_written_after_as_of_counts_as_missing(
    store: RunStore, claims: list[Claim]
) -> None:
    late = claim(7, docs(1)[0], created_at=AS_OF + timedelta(hours=2))
    store.objects.put(late)
    est = estimate(store, rationale=f"see {late.id}")
    assert gates.rationale_ids(view(store), DATA, est, AS_OF).status == "fail"


def test_an_existing_but_uncited_id_fails(store: RunStore, claims: list[Claim]) -> None:
    est = estimate(store, rationale=f"see {claims[2].id} and {claims[2].source_id}")
    r = gates.rationale_ids(view(store), DATA, est, AS_OF)
    assert r.status == "fail"
    assert any("does not cite" in x for x in r.reasons)
    assert any("no cited claim quotes it" in x for x in r.reasons)


def test_market_evidence_in_a_rationale_must_exist_and_be_used(
    store: RunStore, claims: list[Claim]
) -> None:
    m = evidence()
    store.objects.put(m)
    est = estimate(rationale=f"the market agrees ({m.id}@v1)")
    assert gates.rationale_ids(view(store), DATA, est, AS_OF, [m]).status == "pass"
    assert gates.rationale_ids(view(store), DATA, est, AS_OF, []).status == "fail"
    est2 = estimate(rationale=f"see {m.id}@v7")
    assert "does not exist" in gates.rationale_ids(view(store), DATA, est2, AS_OF, [m]).reasons[0]


def test_an_unknown_document_fails(store: RunStore, claims: list[Claim]) -> None:
    est = estimate(store, rationale="doc_9999 says so")
    assert gates.rationale_ids(view(store), DATA, est, AS_OF).status == "fail"


# ------------------------------------------------------------------ overconfidence (flags only)


def test_overconfidence_passes_a_wide_well_sourced_estimate(
    store: RunStore, claims: list[Claim]
) -> None:
    assert gates.overconfidence(view(store), estimate(store), None, SET, AN).status == "pass"


def test_a_prior_narrower_than_min_prior_sd_is_flagged(
    store: RunStore, claims: list[Claim]
) -> None:
    r = gates.overconfidence(view(store), estimate(store, sd=0.005), None, SET, AN)
    assert r.status == "flag" and "min_prior_sd 0.02" in r.reasons[0]


def test_too_few_independent_sources_is_flagged(store: RunStore, claims: list[Claim]) -> None:
    same_doc = claim(5, docs(1)[0])  # same source as claim 1
    store.objects.put(same_doc)
    est = estimate(store, claim_ids=[claims[0].id, same_doc.id])
    r = gates.overconfidence(view(store), est, None, SET, AN)
    assert r.status == "flag" and "1 distinct source" in r.reasons[0]
    assert r.details["distinct_sources"] == 1
    with_price = estimate(claim_ids=[claims[0].id], price_refs=[price_ref()])
    assert gates.overconfidence(view(store), with_price, None, SET, AN).status == "pass"


def test_with_commit_to_views_a_wide_one_source_estimate_is_not_flagged(
    store: RunStore, claims: list[Claim]
) -> None:
    """7c v2.1: sd >= max(wide_sd, |mean|) is honest about resting on one source."""
    one = [claims[0].id]
    wide = estimate(claim_ids=one, mean=0.02, sd=0.04)
    assert gates.overconfidence(view(store), wide, None, SET, AN).status == "flag"  # off
    r = gates.overconfidence(view(store), wide, None, SET, AN, wide_sd=0.04)
    assert r.status == "pass"
    narrow = estimate(claim_ids=one, mean=0.05, sd=0.04)  # sd below |mean|
    r = gates.overconfidence(view(store), narrow, None, SET, AN, wide_sd=0.04)
    assert r.status == "flag" and "1 distinct source" in r.reasons[0]
    below = estimate(claim_ids=one, mean=0.01, sd=0.03)  # sd below wide_sd
    assert gates.overconfidence(view(store), below, None, SET, AN, wide_sd=0.04).status == "flag"


def test_narrowing_without_new_evidence_is_flagged(store: RunStore, claims: list[Claim]) -> None:
    old = estimate(sd=0.04)
    new = estimate(version=2, sd=0.03)
    r = gates.overconfidence(view(store), new, old, SET, AN)
    assert r.status == "flag" and "narrowed" in r.reasons[0]
    with_new = estimate(version=2, sd=0.03, claim_ids=[c.id for c in claims])
    assert gates.overconfidence(view(store), with_new, old, SET, AN).status == "pass"


def test_overconfidence_skips_a_null(store: RunStore, claims: list[Claim]) -> None:
    null = estimate(store, status="no_detectable_effect", rationale="nothing found")
    assert gates.overconfidence(view(store), null, None, SET, AN).status == "skipped"


# ------------------------------------------------------------------ placebo, honest null


def test_placebo_passes_for_passed_evidence_and_skips_without() -> None:
    assert gates.placebo([evidence()], AN).status == "pass"
    assert gates.placebo([], AN).status == "skipped"


@pytest.mark.parametrize("m", [evidence(passed=False, placebo_p=0.4), evidence(placebo_p=0.2)])
def test_placebo_fails_when_the_placebo_does_not_clear(m) -> None:  # type: ignore[no-untyped-def]
    assert gates.placebo([m], AN).status == "fail"


def test_honest_null_passes_without_a_number_and_needs_a_reason() -> None:
    assert (
        gates.honest_null(estimate(status="no_detectable_effect", rationale="no link found")).status
        == "pass"
    )
    assert (
        gates.honest_null(estimate(status="no_detectable_effect", rationale=" ")).status == "fail"
    )
    assert gates.honest_null(estimate()).status == "skipped"


def test_market_evidence_point_in_time() -> None:
    assert gates.market_evidence_point_in_time(evidence(), AS_OF).status == "pass"
    late = evidence(created_at=AS_OF + timedelta(hours=1), as_of=AS_OF + timedelta(hours=1))
    assert gates.market_evidence_point_in_time(late, AS_OF).status == "fail"
    assert T0 < AS_OF
