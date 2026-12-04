"""7c v2.1 ``market_prior_from_unpassed``: evidence that did not pass still gives a number.

The latest market evidence with a beta and se is combined with the research cells (a null or
missing cell: the wide neutral prior) whether it passed or not; the forecast keeps the label "no
detectable effect" next to the number when nothing else stands behind it.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_aggregate import est
from test_aggregate_bayesian import bands, full, mev, nulls_for_a, run

from harness.core.models import ImpactEstimate, MarketEvidence
from harness.quant.bayesian import BayesInputs, latest_passed, usable_evidence
from harness.quant.combine import CellPrior, combine_driver
from harness.quant.joint import IndependentOutcomes


def run21(estimates: list[ImpactEstimate], evidence: list[MarketEvidence], **kw: Any):  # type: ignore[no-untyped-def]
    bayes = BayesInputs(
        bands=bands(),
        joint=IndependentOutcomes(),
        market_evidence=evidence,
        mc_draws=50_000,
        neutral_prior_sd=0.10,
        min_prior_sd=None,
        unpassed_prior=True,
    )
    return run(estimates, evidence, bayes=bayes, **kw)


def all_null() -> list[ImpactEstimate]:
    return [
        est(f"est_n{i}", o, status="no_detectable_effect")
        for i, o in enumerate(["out_A_yes", "out_A_no", "out_B_yes", "out_B_no"])
    ]


def insufficient(contract: str = "A", *, version: int) -> MarketEvidence:
    return MarketEvidence(
        id=f"mev_tgt_X_{contract}",
        version=version,
        created_at=mev().created_at,
        target_id="tgt_X",
        contract_id=contract,
        venue="V",
        as_of=mev().as_of,
        lookback_start=mev().lookback_start,
        move_pts=8.0,
        move_past_threshold=True,
        status="insufficient_data",
        note="too few bars",
    )


def test_off_a_null_stays_null() -> None:
    f = run(all_null(), [mev("A", passed=False), mev("B", passed=False)]).forecasts[0]
    assert f.status == "no_detectable_effect" and f.mean is None
    assert not f.no_detectable_label


def test_on_every_null_gets_a_labelled_number_from_unpassed_evidence() -> None:
    ev = [mev("A", passed=False, beta=0.3, se=0.4), mev("B", passed=False, beta=-0.2, se=0.3)]
    r = run21(all_null(), ev)
    f = r.forecasts[0]
    assert f.status == "estimated" and f.mean is not None and f.ci_low is not None
    assert f.method == "bayesian_market_prior" and f.no_detectable_label
    assert f.market_evidence_refs == ["mev_tgt_X_A@v1", "mev_tgt_X_B@v1"]
    yes, no = r.cells[("out_A_yes", "tgt_X")], r.cells[("out_A_no", "tgt_X")]
    assert yes.status == "estimated" and yes.method == "market_led" and yes.market_prior
    assert "did not pass" in (yes.note or "")
    # the blend is exactly the passed-evidence combine with the neutral prior (shrunk to 0)
    post = combine_driver(CellPrior.neutral(0.10), CellPrior.neutral(0.10), beta=0.3, se=0.4)
    assert yes.mean - no.mean == pytest.approx(post.gap_mean)  # type: ignore[operator]
    assert 0 < post.gap_mean < 0.3


def test_on_a_research_number_with_unpassed_evidence_has_no_label() -> None:
    f = run21(full(), [mev("A", passed=False)]).forecasts[0]
    assert f.status == "estimated" and f.method == "bayesian_market_prior"
    assert not f.no_detectable_label


def test_on_passed_evidence_is_used_as_before_and_unlabelled() -> None:
    a = run(nulls_for_a(), [mev(beta=-0.08, se=0.004)]).forecasts[0]
    b = run21(nulls_for_a(), [mev(beta=-0.08, se=0.004)]).forecasts[0]
    assert a.mean == b.mean and a.method == b.method == "bayesian_market_led"
    assert not b.no_detectable_label


def test_on_a_pending_cell_gets_a_number_too() -> None:
    est_ = nulls_for_a(a_yes="pending", a_no="missing")
    assert run(est_).forecasts[0].status == "pending"
    f = run21(est_, [mev("A", passed=False)]).forecasts[0]
    assert f.status == "estimated" and f.mean is not None


def test_insufficient_data_falls_back_to_the_newest_version_with_a_beta() -> None:
    ev = [mev("A", passed=False, beta=0.3, version=1), insufficient("A", version=2)]
    chosen = usable_evidence(ev, unpassed=True)[("tgt_X", "A")]
    assert chosen.version == 1
    r = run21(nulls_for_a(), ev)
    assert r.cells[("out_A_yes", "tgt_X")].market_evidence_ref == "mev_tgt_X_A@v1"


def test_insufficient_data_alone_gives_no_number() -> None:
    f = run21(all_null(), [insufficient("A", version=1), insufficient("B", version=1)]).forecasts[0]
    assert f.status == "no_detectable_effect" and f.mean is None


def test_usable_evidence_off_is_latest_passed() -> None:
    ev = [mev("A"), mev("B", passed=False)]
    assert usable_evidence(ev, unpassed=False) == latest_passed(ev)
    assert set(usable_evidence(ev, unpassed=True)) == {("tgt_X", "A"), ("tgt_X", "B")}
