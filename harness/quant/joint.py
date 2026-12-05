"""Joint outcomes of several drivers (phase-4.md §4c; design §14, open question §16.5). Math only.

ASSUMPTION (open question 5; docs/decisions.md "Joint outcomes: Gaussian copula"): the drivers'
outcomes are joined by a **Gaussian copula** whose correlation is the correlation of the
drivers' hourly **logit changes** over the history up to ``as_of``. Driver ``d`` resolves yes
when ``Phi(z_d) < p_d``, ``z ~ N(0, R)``, so each driver keeps its own probability and only the
dependence comes from ``R``. The correlation of logit changes is a stand-in for the correlation
of the latent outcome variables; a contract that prices the combination directly would be a
better source and can replace this model through :class:`JointOutcomeModel`.

``R`` falls back to the identity when fewer than ``min_obs`` paired changes exist (a driver with
too little history is independent of the others), and is projected to a valid correlation
matrix when the estimate is not positive definite.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
import numpy.typing as npt
import pandas as pd
from scipy.special import ndtr

FloatArray = npt.NDArray[np.float64]
BoolArray = npt.NDArray[np.bool_]
_EDGE = 1e-4
_MIN_EIG = 1e-6


class JointOutcomeModel(Protocol):
    name: str

    def sample(self, p: FloatArray, rng: np.random.Generator) -> BoolArray:
        """Outcomes (True = yes), shape ``p.shape`` = (draws, drivers)."""
        ...


class IndependentOutcomes:
    name = "independent"

    def sample(self, p: FloatArray, rng: np.random.Generator) -> BoolArray:
        out: BoolArray = rng.random(p.shape) < p
        return out


class GaussianCopula:
    name = "gaussian_copula"

    def __init__(self, corr: FloatArray) -> None:
        corr = np.asarray(corr, dtype=float)
        if corr.ndim != 2 or corr.shape[0] != corr.shape[1]:
            raise ValueError("corr must be square")
        self.corr = nearest_correlation(corr)
        self._chol = np.linalg.cholesky(self.corr)

    def sample(self, p: FloatArray, rng: np.random.Generator) -> BoolArray:
        if p.shape[1] != self.corr.shape[0]:
            raise ValueError("p has a different number of drivers than corr")
        z = rng.standard_normal(p.shape) @ self._chol.T
        out: BoolArray = ndtr(z) < p
        return out


class BlockJoint:
    """The first ``n_core`` drivers from ``core``; every later driver independently (7c v3: a
    scoped driver is independent of every other driver). The core draws come first from the same
    generator, so with no later driver this equals ``core``."""

    def __init__(self, core: JointOutcomeModel, n_core: int) -> None:
        if n_core < 0:
            raise ValueError("n_core must be >= 0")
        self.core = core
        self.n_core = n_core
        self.name = f"{core.name}+independent"

    def sample(self, p: FloatArray, rng: np.random.Generator) -> BoolArray:
        k = self.n_core
        if k > p.shape[1]:
            raise ValueError("more core drivers than drivers")
        head = self.core.sample(p[:, :k], rng) if k else np.zeros((p.shape[0], 0), dtype=bool)
        tail = rng.random(p[:, k:].shape) < p[:, k:]
        out: BoolArray = np.concatenate([head, tail], axis=1)
        return out


@dataclass(frozen=True)
class CorrelationEstimate:
    contract_ids: tuple[str, ...]
    corr: FloatArray
    n_obs: int  # paired hourly logit changes used
    note: str | None = None


def nearest_correlation(m: FloatArray) -> FloatArray:
    """Clip eigenvalues to a small positive floor and rescale to a unit diagonal."""
    m = (np.asarray(m, dtype=float) + np.asarray(m, dtype=float).T) / 2
    w, v = np.linalg.eigh(m)
    if w.min() >= _MIN_EIG:
        return m
    fixed = (v * np.maximum(w, _MIN_EIG)) @ v.T
    d = np.sqrt(np.diag(fixed))
    out: FloatArray = fixed / np.outer(d, d)
    return out


def _logit(p: pd.Series) -> pd.Series:
    q = p.astype(float).clip(_EDGE, 1 - _EDGE)
    return pd.Series(np.log(q / (1 - q)), index=q.index)


def logit_change_correlation(
    probabilities: Mapping[str, pd.Series], contract_ids: Sequence[str], *, min_obs: int
) -> CorrelationEstimate:
    """Correlation of hourly logit changes; ``probabilities`` already cut at ``as_of``."""
    ids = tuple(contract_ids)
    k = len(ids)
    corr = np.eye(k)
    changes = {}
    for cid in ids:
        s = probabilities.get(cid, pd.Series(dtype=float)).dropna()
        if len(s) > 1:
            s = s[~s.index.duplicated(keep="last")].sort_index()
            changes[cid] = _logit(s).diff().dropna()
    notes: list[str] = []
    n_min: int | None = None
    for i in range(k):
        for j in range(i + 1, k):
            a, b = changes.get(ids[i]), changes.get(ids[j])
            if a is None or b is None:
                n = 0
            else:
                both = pd.concat([a, b], axis=1, join="inner").dropna()
                n = len(both)
                if n >= min_obs and both.std().min() > 0:
                    corr[i, j] = corr[j, i] = float(np.corrcoef(both.T.to_numpy())[0, 1])
            n_min = n if n_min is None else min(n_min, n)
            if n < min_obs:
                notes.append(f"{ids[i]}/{ids[j]}: {n} paired changes < {min_obs}, independent")
    return CorrelationEstimate(ids, nearest_correlation(corr), n_min or 0, "; ".join(notes) or None)
