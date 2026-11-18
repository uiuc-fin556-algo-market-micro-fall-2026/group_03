"""Aggregator, ``aggregation: bayesian`` (phase-4.md §4c): combine + band + joint + Monte Carlo."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest
from test_aggregate import CLAIMS, est

from harness.core.models import EFFECT_UNITS, ImpactEstimate, ImpactTarget, MarketEvidence
from harness.quant.aggregate import Driver, aggregate
from harness.quant.band import ProbabilityBand
from harness.quant.bayesian import BayesInputs
from harness.quant.joint import GaussianCopula, IndependentOutcomes

T0 = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
DRIVERS = [Driver("A", "out_A_yes", "out_A_no"), Driver("B", "out_B_yes", "out_B_no")]
TARGET = ImpactTarget(id="tgt_X", created_at=T0, target_id="X", kind="asset", ticker="X")


def mev(
    contract: str = "A",
    *,
    passed: bool = True,
    beta: float = -0.08,
    se: float = 0.005,
    version: int = 1,
    target: str = "tgt_X",
) -> MarketEvidence:
    common: dict[str, Any] = dict(
        id=f"mev_{target}_{contract}",
        version=version,
        created_at=T0,
        target_id=target,
        contract_id=contract,
        venue="V",
        as_of=T0,
        lookback_start=T0 - timedelta(days=60),
        move_pts=8.0,
        beta=beta,
        se=se,
        move_past_threshold=True,
        residual_significant=True,
        placebo_clear=passed,
        placebo_p=0.01 if passed else 0.4,
        status="passed" if passed else "no_detectable_market_evidence",
    )
    return MarketEvidence(**common)


def full(
    ay: float = -0.02, an: float = 0.0, by: float = 0.01, bn: float = 0.0
) -> list[ImpactEstimate]:
    return [
        est("est_1", "out_A_yes", mean=ay, sd=0.01),
        est("est_2", "out_A_no", mean=an, sd=0.01),
        est("est_3", "out_B_yes", mean=by, sd=0.01),
        est("est_4", "out_B_no", mean=bn, sd=0.01),
    ]


def bands(sd: float = 0.0, pa: float = 0.4, pb: float = 0.7) -> dict[str, ProbabilityBand]:
    return {"A": ProbabilityBand("A", pa, sd), "B": ProbabilityBand("B", pb, sd)}


def run(
    estimates: list[ImpactEstimate],
    evidence: list[MarketEvidence] | None = None,
    probs: dict[str, float | None] | None = None,
    **kw: Any,
):  # type: ignore[no-untyped-def]
    b = kw.pop("bayes", None) or BayesInputs(
        bands=kw.pop("bands", bands()),
        joint=kw.pop("joint", IndependentOutcomes()),
        market_evidence=evidence or [],
        mc_draws=kw.pop("mc_draws", 50_000),
        neutral_prior_sd=0.10,
        min_prior_sd=kw.pop("min_prior_sd", None),
        shape=kw.pop("shape", True),
    )
    return aggregate(
        scenario_id="scn_t",
        as_of=T0,
        targets=[TARGET],
        drivers=DRIVERS,
        probabilities=probs if probs is not None else {"A": 0.4, "B": 0.7},
        estimates=estimates,
        claims=CLAIMS,
        aggregation="bayesian",
        bayes=b,
        **kw,
    )


def test_without_market_evidence_or_band_it_matches_the_simple_mixture() -> None:
    simple = aggregate(
        scenario_id="scn_t",
        as_of=T0,
        targets=[TARGET],
        drivers=DRIVERS,
        probabilities={"A": 0.4, "B": 0.7},
        estimates=full(),
        claims=CLAIMS,
    ).forecasts[0]
    f = run(full()).forecasts[0]
    assert simple.method == "simple"
    assert f.method == "bayesian" and f.status == "estimated"
    assert f.mean == pytest.approx(simple.mean, abs=3e-4)
    z80 = 1.2816
    assert f.sd == pytest.approx((simple.ci_high - simple.ci_low) / (2 * z80), rel=0.02)  # type: ignore[operator]
    assert [i.level for i in f.intervals] == [0.5, 0.8, 0.95]
    assert (f.ci_low, f.ci_high) == (f.intervals[1].low, f.intervals[1].high)
    assert f.units == EFFECT_UNITS and f.mc_draws == 50_000 and f.joint_model == "independent"
    assert f.market_evidence_refs == []


def test_reproducible() -> None:
    assert run(full()).forecasts[0] == run(full()).forecasts[0]


def test_passed_evidence_is_combined_and_cited() -> None:
    r = run(full(), [mev(beta=-0.08, se=0.002)])
    yes, no = r.cells[("out_A_yes", "tgt_X")], r.cells[("out_A_no", "tgt_X")]
    assert yes.method == no.method == "research_and_market"
    assert yes.mean - no.mean == pytest.approx(-0.08, abs=0.003)  # type: ignore[operator]
    assert yes.prior_mean == -0.02 and yes.market_evidence_ref == "mev_tgt_X_A@v1"
    assert r.cells[("out_B_yes", "tgt_X")].method == "research"
    assert r.forecasts[0].market_evidence_refs == ["mev_tgt_X_A@v1"]
    assert r.forecasts[0].method == "bayesian"


def test_evidence_that_did_not_pass_is_ignored() -> None:
    plain = run(full()).forecasts[0]
    failed = run(full(), [mev(passed=False)]).forecasts[0]
    assert failed.mean == plain.mean and failed.market_evidence_refs == []


def test_only_the_latest_evidence_version_counts() -> None:
    r = run(full(), [mev(beta=-0.08, se=0.002, version=1), mev(passed=False, version=2)])
    assert r.forecasts[0].market_evidence_refs == []
    r2 = run(full(), [mev(passed=False, version=1), mev(beta=-0.08, se=0.002, version=2)])
    assert r2.forecasts[0].market_evidence_refs == ["mev_tgt_X_A@v2"]


def test_evidence_for_another_target_is_ignored() -> None:
    r = run(full(), [mev(target="tgt_Y")])
    assert r.forecasts[0].market_evidence_refs == []


def nulls_for_a(
    *, a_yes: str = "no_detectable_effect", a_no: str = "no_detectable_effect"
) -> list[ImpactEstimate]:
    out = [e for e in full() if not e.outcome_id.startswith("out_A")]
    for oid, status in (("out_A_yes", a_yes), ("out_A_no", a_no)):
        if status != "missing":
            out.append(est(f"est_n_{oid}", oid, status=status))
    return out


def test_a_null_stays_null_when_the_evidence_did_not_pass() -> None:
    r = run(nulls_for_a(), [mev(passed=False)])
    assert r.cells[("out_A_yes", "tgt_X")].status == "no_detectable_effect"
    assert r.cells[("out_A_yes", "tgt_X")].mean is None
    assert r.forecasts[0].method == "bayesian"  # driver B still has numbers


def test_all_null_without_passed_evidence_is_no_detectable_effect() -> None:
    est_all_null = [
        est(f"est_n{i}", o, status="no_detectable_effect")
        for i, o in enumerate(["out_A_yes", "out_A_no", "out_B_yes", "out_B_no"])
    ]
    f = run(est_all_null, [mev(passed=False)]).forecasts[0]
    assert f.status == "no_detectable_effect" and f.mean is None and f.intervals == []


@pytest.mark.parametrize("a_yes", ["no_detectable_effect", "missing", "pending"])
def test_passed_evidence_fills_a_null_or_missing_cell_market_led(a_yes: str) -> None:
    r = run(nulls_for_a(a_yes=a_yes, a_no="no_detectable_effect"), [mev(beta=-0.08, se=0.004)])
    yes = r.cells[("out_A_yes", "tgt_X")]
    assert yes.status == "estimated" and yes.method == "market_led"
    assert yes.prior_mean == 0.0 and yes.prior_sd == 0.10
    assert yes.mean - r.cells[("out_A_no", "tgt_X")].mean == pytest.approx(-0.08, abs=0.005)  # type: ignore[operator]
    f = r.forecasts[0]
    assert f.status == "estimated" and f.method == "bayesian_market_led"


def test_a_pending_cell_without_evidence_keeps_the_forecast_pending() -> None:
    f = run(nulls_for_a(a_yes="missing", a_no="pending")).forecasts[0]
    assert f.status == "pending" and f.mean is None


def test_missing_probability_is_pending() -> None:
    assert run(full(), probs={"A": None, "B": 0.7}).forecasts[0].status == "pending"


def test_band_sd_is_recorded_and_widens_the_interval() -> None:
    tight = [e.model_copy(update={"sd": 0.003}) for e in full(ay=-0.05)[:2]] + [
        est("est_nb_y", "out_B_yes", status="no_detectable_effect"),
        est("est_nb_n", "out_B_no", status="no_detectable_effect"),
    ]
    probs: dict[str, float | None] = {"A": 0.08, "B": 0.7}
    narrow = run(tight, probs=probs, bands=bands(0.0, pa=0.08)).forecasts[0]
    wide = run(tight, probs=probs, bands=bands(0.06, pa=0.08)).forecasts[0]
    assert wide.probability_band_sd == {"A": 0.06, "B": 0.06}
    assert (wide.ci_high - wide.ci_low) > 1.2 * (narrow.ci_high - narrow.ci_low)  # type: ignore[operator]


def test_the_copula_is_recorded() -> None:
    f = run(full(), joint=GaussianCopula(np.array([[1, 0.5], [0.5, 1]]))).forecasts[0]
    assert f.joint_model == "gaussian_copula"


def test_the_minimum_prior_width_is_applied_when_combining() -> None:
    r = run(full(), [mev(beta=-0.08, se=0.02)], min_prior_sd=0.05)
    assert r.cells[("out_A_yes", "tgt_X")].prior_sd == 0.05
