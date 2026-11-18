"""Joint outcomes: the Gaussian-copula ASSUMPTION behind an interface (phase-4.md §4c)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from harness.quant.joint import (
    GaussianCopula,
    IndependentOutcomes,
    JointOutcomeModel,
    logit_change_correlation,
    nearest_correlation,
)


def logit_paths(rho: float, n: int, seed: int) -> dict[str, pd.Series]:
    rng = np.random.default_rng(seed)
    z = rng.multivariate_normal([0, 0], [[1, rho], [rho, 1]], size=n) * 0.05
    logit = np.cumsum(z, axis=0)
    idx = pd.date_range("2026-09-01", periods=n, freq="h", tz="UTC")
    p = 1 / (1 + np.exp(-logit))
    return {"A": pd.Series(p[:, 0], idx), "B": pd.Series(p[:, 1], idx)}


def test_both_models_satisfy_the_interface() -> None:
    models: list[JointOutcomeModel] = [IndependentOutcomes(), GaussianCopula(np.eye(2))]
    assert [m.name for m in models] == ["independent", "gaussian_copula"]


@pytest.mark.parametrize("rho", [-0.6, 0.0, 0.7])
def test_the_correlation_of_logit_changes_is_recovered(rho: float) -> None:
    est = logit_change_correlation(logit_paths(rho, 2000, 1), ["A", "B"], min_obs=48)
    assert est.n_obs == 1999
    assert est.corr[0, 1] == pytest.approx(rho, abs=0.06)
    assert est.note is None


def test_too_little_history_gives_independence() -> None:
    est = logit_change_correlation(logit_paths(0.8, 20, 1), ["A", "B"], min_obs=48)
    assert est.corr.tolist() == [[1.0, 0.0], [0.0, 1.0]]
    assert est.note is not None and "19" in est.note


def test_a_driver_without_history_is_independent_of_the_others() -> None:
    paths = logit_paths(0.8, 500, 1)
    est = logit_change_correlation(
        {"A": paths["A"], "B": paths["B"], "C": pd.Series(dtype=float)},
        ["A", "B", "C"],
        min_obs=48,
    )
    assert est.corr[2].tolist() == [0.0, 0.0, 1.0]
    assert est.corr[0, 1] > 0.6


def test_nearest_correlation_makes_an_invalid_matrix_valid() -> None:
    bad = np.array([[1.0, 0.9, -0.9], [0.9, 1.0, 0.9], [-0.9, 0.9, 1.0]])
    fixed = nearest_correlation(bad)
    assert np.all(np.linalg.eigvalsh(fixed) > 0)
    assert np.allclose(np.diag(fixed), 1.0)


@pytest.mark.parametrize(
    "model", [IndependentOutcomes(), GaussianCopula(np.array([[1, 0.7], [0.7, 1]]))]
)
def test_each_driver_keeps_its_own_probability(model: JointOutcomeModel) -> None:
    p = np.tile([0.3, 0.8], (100_000, 1))
    o = model.sample(p, np.random.default_rng(2))
    assert o.dtype == bool and o.shape == p.shape
    assert o.mean(axis=0) == pytest.approx([0.3, 0.8], abs=0.006)


def test_the_copula_makes_outcomes_move_together() -> None:
    p = np.full((100_000, 2), 0.5)
    rng = np.random.default_rng(4)
    same_cop = (GaussianCopula(np.array([[1, 0.8], [0.8, 1]])).sample(p, rng)).all(axis=1).mean()
    same_ind = IndependentOutcomes().sample(p, rng).all(axis=1).mean()
    assert same_ind == pytest.approx(0.25, abs=0.01)
    assert same_cop > 0.39  # P(both yes) = 1/4 + asin(0.8) / (2 pi) ~ 0.40


def test_a_fixed_driver_leaves_the_others_at_their_own_odds() -> None:
    """Session 5d what-if (ASSUMPTION, docs/decisions.md "What-if picks"): p = 1 or 0 fixes a
    driver's outcome in every draw; a strongly correlated driver keeps its own probability (it
    is not conditioned on the fixed one)."""
    copula = GaussianCopula(np.array([[1.0, 0.9], [0.9, 1.0]]))
    rng = np.random.default_rng(5)
    n = 40_000
    for fixed in (1.0, 0.0):
        p = np.column_stack([np.full(n, fixed), np.full(n, 0.3)])
        out = copula.sample(p, rng)
        assert out[:, 0].all() if fixed else not out[:, 0].any()
        assert out[:, 1].mean() == pytest.approx(0.3, abs=0.01)
