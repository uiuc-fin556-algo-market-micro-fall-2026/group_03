"""Forecast aggregator (v1 simple weighting; phase-2.md §2d, design §9 step 1)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from statistics import NormalDist
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from harness.core.models import Claim, ImpactEstimate, ImpactTarget, PriceRef
from harness.quant.aggregate import (
    PRICE_REF_CONFIDENCE,
    Cell,
    Driver,
    aggregate,
    combine_cell,
    driver_mixture,
    evidence_score,
)

T0 = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


def claim(cid: str, source: str, conf: float) -> Claim:
    return Claim(
        id=cid,
        created_at=T0,
        text="t",
        source_id=source,
        source_url=f"synthetic://{source}",
        quoted_span="quoted words here",
        retrieved_at=T0,
        published_at=T0,
        confidence=conf,
    )


CLAIMS = {
    c.id: c
    for c in [
        claim("clm_a", "doc_1", 0.8),
        claim("clm_b", "doc_1", 0.6),  # same source as clm_a
        claim("clm_c", "doc_2", 0.4),
    ]
}


def est(eid: str, outcome: str = "out_A_yes", target: str = "tgt_X", **kw: Any) -> ImpactEstimate:
    base: dict[str, Any] = dict(
        id=eid,
        created_at=T0,
        outcome_id=outcome,
        target_id=target,
        status="estimated",
        mean=0.02,
        sd=0.01,
        horizon=timedelta(days=1),
        claim_ids=["clm_a"],
        method="m",
    )
    data = base | kw
    if data["status"] != "estimated":
        data["mean"] = data["sd"] = None
    return ImpactEstimate.model_validate(data)


def ref() -> PriceRef:
    return PriceRef(ticker="X", start=T0 - timedelta(days=1), end=T0)


# ------------------------------------------------------------------ evidence score


def test_evidence_score_is_distinct_sources_times_mean_confidence() -> None:
    assert evidence_score(est("est_1", claim_ids=["clm_a"]), CLAIMS) == pytest.approx(1 * 0.8)
    # clm_a and clm_b share a source: 1 source x mean(0.8, 0.6)
    assert evidence_score(est("est_1", claim_ids=["clm_a", "clm_b"]), CLAIMS) == pytest.approx(0.7)
    # two sources x mean(0.8, 0.6, 0.4)
    two = est("est_1", claim_ids=["clm_a", "clm_b", "clm_c"])
    assert evidence_score(two, CLAIMS) == pytest.approx(2 * 0.6)


def test_price_refs_count_as_a_source_with_fixed_confidence() -> None:
    only_price = est("est_1", claim_ids=[], price_refs=[ref()])
    assert evidence_score(only_price, CLAIMS) == pytest.approx(PRICE_REF_CONFIDENCE)
    both = est("est_1", claim_ids=["clm_a"], price_refs=[ref(), ref()])  # duplicate window once
    assert evidence_score(both, CLAIMS) == pytest.approx(2 * (0.8 + 0.5) / 2)


def test_unknown_claims_add_nothing() -> None:
    assert evidence_score(est("est_1", claim_ids=["clm_missing"]), CLAIMS) == 0.0


# ------------------------------------------------------------------ cells


def test_cell_weights_estimates_by_evidence_score() -> None:
    a = est("est_1", mean=0.01, sd=0.01, claim_ids=["clm_a"])  # score 0.8
    b = est("est_2", mean=0.04, sd=0.02, claim_ids=["clm_c"])  # score 0.4
    cell = combine_cell("out_A_yes", "tgt_X", [a, b], CLAIMS)
    w_a, w_b = 0.8 / 1.2, 0.4 / 1.2
    mean = w_a * 0.01 + w_b * 0.04
    var = w_a * (0.01**2 + 0.01**2) + w_b * (0.02**2 + 0.04**2) - mean**2
    assert cell.status == "estimated"
    assert cell.mean == pytest.approx(mean) and cell.sd == pytest.approx(math.sqrt(var))
    assert cell.weights == pytest.approx({"est_1": w_a, "est_2": w_b})
    assert cell.estimate_ids == ("est_1", "est_2")


def test_nulls_in_a_numeric_cell_are_listed_but_do_not_move_it() -> None:
    a = est("est_1", mean=0.03, sd=0.01)
    n = est("est_2", status="no_detectable_effect")
    cell = combine_cell("out_A_yes", "tgt_X", [a, n], CLAIMS)
    assert cell.status == "estimated" and cell.mean == pytest.approx(0.03)
    assert cell.null_ids == ("est_2",)


def test_cell_statuses() -> None:
    null = combine_cell("o", "t", [est("est_1", status="no_detectable_effect")], CLAIMS)
    assert (null.status, null.mean, null.sd) == ("no_detectable_effect", None, None)
    pend = combine_cell("o", "t", [est("est_1", status="pending")], CLAIMS)
    assert pend.status == "pending"
    empty = combine_cell("o", "t", [], CLAIMS)
    assert empty.status == "pending" and empty.note == "no estimate"
    mixed = combine_cell(
        "o",
        "t",
        [est("est_1", status="pending"), est("est_2", status="no_detectable_effect")],
        CLAIMS,
    )
    assert mixed.status == "no_detectable_effect"  # a conclusion beats a gap


def test_estimated_cell_without_evidence_weight_is_pending() -> None:
    cell = combine_cell("o", "t", [est("est_1", claim_ids=["clm_missing"])], CLAIMS)
    assert cell.status == "pending" and cell.note == "no evidence weight"


# ------------------------------------------------------------------ mixture (design §9 step 1)


def cell(status: str, mean: float | None = None, sd: float | None = None) -> Cell:
    return Cell(outcome_id="o", target_id="t", status=status, mean=mean, sd=sd)  # type: ignore[arg-type]


def test_binary_mixture_matches_the_design_formula() -> None:
    p, my, sy, mn, sn = 0.6, 0.05, 0.02, -0.03, 0.01
    mean, var = driver_mixture(p, cell("estimated", my, sy), cell("estimated", mn, sn))  # type: ignore[misc]
    e = p * my + (1 - p) * mn
    assert mean == pytest.approx(e)
    assert var == pytest.approx(p * (sy**2 + my**2) + (1 - p) * (sn**2 + mn**2) - e**2)


def test_null_cell_counts_as_zero_in_the_math_only() -> None:
    mean, var = driver_mixture(0.25, cell("estimated", 0.04, 0.02), cell("no_detectable_effect"))  # type: ignore[misc]
    assert mean == pytest.approx(0.25 * 0.04)
    assert var == pytest.approx(0.25 * (0.02**2 + 0.04**2) - (0.25 * 0.04) ** 2)


def test_pending_cell_gives_no_mixture() -> None:
    assert driver_mixture(0.5, cell("estimated", 0.01, 0.01), cell("pending")) is None


@given(
    p=st.floats(0, 1),
    my=st.floats(-1, 1),
    mn=st.floats(-1, 1),
    sy=st.floats(1e-4, 1),
    sn=st.floats(1e-4, 1),
)
def test_mixture_mean_between_cells_and_variance_non_negative(
    p: float, my: float, mn: float, sy: float, sn: float
) -> None:
    out = driver_mixture(p, cell("estimated", my, sy), cell("estimated", mn, sn))
    assert out is not None
    mean, var = out
    assert min(my, mn) - 1e-12 <= mean <= max(my, mn) + 1e-12
    assert var >= 0


# ------------------------------------------------------------------ aggregate


DRIVERS = [
    Driver(contract_id="A", yes_outcome_id="out_A_yes", no_outcome_id="out_A_no"),
    Driver(contract_id="B", yes_outcome_id="out_B_yes", no_outcome_id="out_B_no"),
]


def target(tid: str) -> ImpactTarget:
    return ImpactTarget(id=tid, created_at=T0, target_id=tid[4:], kind="asset", ticker=tid[4:])


def run(estimates: list[ImpactEstimate], probs: dict[str, float | None] | None = None, **kw: Any):  # type: ignore[no-untyped-def]
    return aggregate(
        scenario_id="scn_test",
        as_of=T0,
        targets=[target("tgt_X")],
        drivers=DRIVERS,
        probabilities=probs or {"A": 0.6, "B": 0.3},
        estimates=estimates,
        claims=CLAIMS,
        **kw,
    )


def full(**means: float) -> list[ImpactEstimate]:
    out = []
    for i, oid in enumerate(["out_A_yes", "out_A_no", "out_B_yes", "out_B_no"]):
        m = means.get(oid)
        if m is None:
            out.append(est(f"est_{i}", outcome=oid, status="no_detectable_effect"))
        else:
            out.append(est(f"est_{i}", outcome=oid, mean=m, sd=0.01))
    return out


def test_drivers_add_up_and_the_interval_is_normal_at_80_percent() -> None:
    res = run(full(out_A_yes=0.05, out_A_no=-0.02, out_B_yes=0.01))
    [f] = res.forecasts
    e_a = 0.6 * 0.05 + 0.4 * -0.02
    v_a = 0.6 * (0.01**2 + 0.05**2) + 0.4 * (0.01**2 + 0.02**2) - e_a**2
    e_b = 0.3 * 0.01
    v_b = 0.3 * (0.01**2 + 0.01**2) - e_b**2
    assert f.status == "estimated" and f.id == "fct_tgt_X" and f.ci_level == 0.8
    assert f.mean == pytest.approx(e_a + e_b)
    z = NormalDist().inv_cdf(0.9)
    half = z * math.sqrt(v_a + v_b)
    assert (f.ci_low, f.ci_high) == (pytest.approx(f.mean - half), pytest.approx(f.mean + half))
    assert f.probabilities_used == pytest.approx(
        {"out_A_yes": 0.6, "out_A_no": 0.4, "out_B_yes": 0.3, "out_B_no": 0.7}
    )
    assert set(f.input_estimate_ids) == {"est_0", "est_1", "est_2", "est_3"}
    assert f.scenario_id == "scn_test" and f.as_of == T0 and f.created_at == T0


def test_all_null_target_has_that_status_and_no_number() -> None:
    [f] = run(full()).forecasts
    assert f.status == "no_detectable_effect"
    assert (f.mean, f.ci_low, f.ci_high, f.ci_level) == (None, None, None, None)
    assert '"mean":null' in f.model_dump_json() and '"mean":0' not in f.model_dump_json()


def test_any_pending_cell_makes_the_forecast_pending() -> None:
    estimates = full(out_A_yes=0.05)
    estimates[3] = est("est_3", outcome="out_B_no", status="pending")
    [f] = run(estimates).forecasts
    assert f.status == "pending" and f.mean is None


def test_missing_probability_makes_the_forecast_pending() -> None:
    [f] = run(full(out_A_yes=0.05), probs={"A": 0.6, "B": None}).forecasts
    assert f.status == "pending"
    assert "out_B_yes" not in f.probabilities_used


def test_matrix_has_every_outcome_target_cell() -> None:
    res = run(full(out_A_yes=0.05))
    assert set(res.cells) == {
        (o, "tgt_X") for o in ["out_A_yes", "out_A_no", "out_B_yes", "out_B_no"]
    }
    assert res.cells[("out_A_yes", "tgt_X")].status == "estimated"
    assert res.cells[("out_A_no", "tgt_X")].status == "no_detectable_effect"


def test_estimates_for_other_targets_are_ignored() -> None:
    stray = est("est_9", target="tgt_OTHER", mean=9.0, sd=1.0)
    [f] = run([*full(out_A_yes=0.05), stray]).forecasts
    assert "est_9" not in f.input_estimate_ids


def test_ci_level_is_a_parameter() -> None:
    [f] = run(full(out_A_yes=0.05), ci_level=0.5).forecasts
    assert f.ci_level == 0.5


def test_held_estimates_are_recorded_on_cells_and_forecasts_never_as_plain_pending() -> None:
    """Phase 4d: an estimate the verifier holds back is not used, and its cell says why."""
    from harness.quant.aggregate import Held

    ests = [e for e in full(out_A_no=-0.01) if e.outcome_id != "out_A_yes"]  # out_A_yes held back
    r = run(ests, held=[Held("est_held", "out_A_yes", "tgt_X", "awaiting_review")])
    cell = r.cells[("out_A_yes", "tgt_X")]
    assert cell.status == "pending" and cell.held == {"est_held": "awaiting_review"}
    assert cell.note == "awaiting review"
    [f] = r.forecasts
    assert f.status == "pending" and f.held_estimates == {"est_held": "awaiting_review"}
    plain = run(ests)
    assert (
        plain.forecasts[0].held_estimates == {}
        and plain.cells[("out_A_yes", "tgt_X")].note == "no estimate"
    )
