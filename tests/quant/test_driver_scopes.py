"""7c v3 driver scopes: a scoped driver applies only to its targets (others get no term at all)
and is drawn independently of every other driver."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from test_aggregate import CLAIMS, est
from test_aggregate_bayesian import T0, bands

from harness.core.models import ImpactTarget
from harness.quant.aggregate import Driver, aggregate, target_drivers
from harness.quant.band import ProbabilityBand
from harness.quant.bayesian import BayesInputs
from harness.quant.joint import BlockJoint, GaussianCopula, IndependentOutcomes

A = Driver("A", "out_A_yes", "out_A_no")
B = Driver("B", "out_B_yes", "out_B_no")
G = Driver("G", "out_G_yes", "out_G_no", frozenset({"tgt_X"}))  # scoped to X only
X = ImpactTarget(id="tgt_X", created_at=T0, target_id="X", kind="asset", ticker="X")
DECOY = ImpactTarget(id="tgt_D", created_at=T0, target_id="D", kind="asset", ticker="D")


def estimates() -> list[Any]:
    out = []
    for t in ("tgt_X", "tgt_D"):
        for o, m in (
            ("out_A_yes", -0.02),
            ("out_A_no", 0.0),
            ("out_B_yes", 0.01),
            ("out_B_no", 0.0),
        ):
            out.append(est(f"est_{o}_{t}", o, target=t, mean=m, sd=0.01))
    out += [
        est("est_g_yes", "out_G_yes", target="tgt_X", mean=-0.05, sd=0.01),
        est("est_g_no", "out_G_no", target="tgt_X", mean=0.0, sd=0.01),
    ]
    return out


def run(p_g: float, *, drivers: list[Driver] | None = None, aggregation: str = "bayesian"):  # type: ignore[no-untyped-def]
    b = {**bands(), "G": ProbabilityBand("G", p_g, 0.0)}
    corr = np.array([[1.0, 0.6], [0.6, 1.0]])
    return aggregate(
        scenario_id="scn_t",
        as_of=T0,
        targets=[X, DECOY],
        drivers=drivers or [G, A, B],
        probabilities={"A": 0.4, "B": 0.7, "G": p_g},
        estimates=estimates(),
        claims=CLAIMS,
        aggregation=aggregation,  # type: ignore[arg-type]
        bayes=BayesInputs(bands=b, joint=GaussianCopula(corr), mc_draws=50_000, shape=False),
    )


def test_unscoped_drivers_come_first_and_a_target_outside_the_scope_has_none() -> None:
    assert target_drivers([G, A, B], "tgt_X") == [A, B, G]
    assert target_drivers([G, A, B], "tgt_D") == [A, B]
    assert target_drivers([A, B], "tgt_D") == [A, B]


@pytest.mark.parametrize("aggregation", ["bayesian", "simple"])
def test_the_decoy_gets_no_term_and_ignores_the_scoped_odds(aggregation: str) -> None:
    lo, hi = run(0.2, aggregation=aggregation), run(0.8, aggregation=aggregation)
    assert ("out_G_yes", "tgt_D") not in lo.cells and ("out_G_no", "tgt_D") not in lo.cells
    d_lo = next(f for f in lo.forecasts if f.target_id == "tgt_D")
    d_hi = next(f for f in hi.forecasts if f.target_id == "tgt_D")
    assert d_lo.mean == d_hi.mean and d_lo.ci_low == d_hi.ci_low
    assert "out_G_yes" not in d_lo.probabilities_used
    # the same as a scenario without the scoped driver at all
    plain = next(
        f
        for f in run(0.2, drivers=[A, B], aggregation=aggregation).forecasts
        if f.target_id == "tgt_D"
    )
    assert d_lo.mean == plain.mean and d_lo.ci_high == plain.ci_high
    # the exposed target moves with the scoped driver's odds: E = p * -0.05
    x_lo = next(f for f in lo.forecasts if f.target_id == "tgt_X")
    x_hi = next(f for f in hi.forecasts if f.target_id == "tgt_X")
    assert x_hi.mean - x_lo.mean == pytest.approx(0.6 * -0.05, abs=2e-3)
    assert x_lo.probabilities_used["out_G_yes"] == 0.2


def test_the_joint_model_is_named_and_the_core_keeps_its_copula() -> None:
    r = run(0.5)
    x = next(f for f in r.forecasts if f.target_id == "tgt_X")
    d = next(f for f in r.forecasts if f.target_id == "tgt_D")
    assert x.joint_model == "gaussian_copula+independent" and d.joint_model == "gaussian_copula"


def test_block_joint_draws_the_tail_independently() -> None:
    core = GaussianCopula(np.array([[1.0, 0.9], [0.9, 1.0]]))
    p = np.tile([0.5, 0.5, 0.3, 0.5], (200_000, 1))
    out = BlockJoint(core, 2).sample(p, np.random.default_rng(1))
    assert out.shape == p.shape
    c = np.corrcoef(out.T.astype(float))
    assert c[0, 1] > 0.5  # the core keeps its dependence
    assert abs(c[0, 2]) < 0.01 and abs(c[2, 3]) < 0.01 and abs(c[1, 3]) < 0.01
    assert out[:, 2].mean() == pytest.approx(0.3, abs=0.005)
    # no tail: the same draws as the core alone
    q = np.tile([0.4, 0.6], (1000, 1))
    a = BlockJoint(core, 2).sample(q, np.random.default_rng(7))
    b = core.sample(q, np.random.default_rng(7))
    assert (a == b).all()
    assert BlockJoint(IndependentOutcomes(), 0).sample(q, np.random.default_rng(3)).shape == q.shape
    with pytest.raises(ValueError):
        BlockJoint(core, 3).sample(q, np.random.default_rng(1))
