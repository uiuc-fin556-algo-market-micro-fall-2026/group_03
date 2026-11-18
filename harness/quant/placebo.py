"""Placebo-timestamp test (phase-4.md §4a; design §9 step 2, §10).

The real statistic is ``estimator(event_windows)``. Each of ``n`` placebo draws places windows of
the same lengths at random rows (seeded), never overlapping an event window, an excluded row
(e.g. a confounded bar) or each other, and evaluates the same estimator. Two-sided empirical
p-value (approved): ``p = (1 + #{|placebo| >= |real|}) / (n + 1)``. Windows are half-open row
ranges ``[start, end)``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from harness.quant.regression import InsufficientData

Window = tuple[int, int]
MAX_TRIES = 200  # placements tried per window before giving up


@dataclass(frozen=True)
class PlaceboResult:
    real: float
    placebo: list[float] = field(repr=False)
    p_value: float
    n: int
    seed: int

    def summary(self) -> dict[str, Any]:
        arr = np.asarray(self.placebo)
        return {
            "real": self.real,
            "p_value": self.p_value,
            "n": self.n,
            "seed": self.seed,
            "placebo_mean": float(arr.mean()),
            "placebo_sd": float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
            "placebo_q05": float(np.quantile(arr, 0.05)),
            "placebo_q95": float(np.quantile(arr, 0.95)),
        }


def placebo_test(
    n_rows: int,
    estimator: Callable[[list[Window]], float],
    event_windows: Sequence[Window],
    *,
    n: int,
    seed: int,
    exclude: Iterable[int] = (),
) -> PlaceboResult:
    if n < 1 or not event_windows:
        raise ValueError("placebo_test needs n >= 1 and at least one event window")
    blocked = np.zeros(n_rows, dtype=bool)
    for s, e in event_windows:
        blocked[s:e] = True
    for i in exclude:
        if 0 <= i < n_rows:
            blocked[i] = True
    real = float(estimator(list(event_windows)))
    rng = np.random.default_rng(seed)
    lengths = [e - s for s, e in event_windows]
    values: list[float] = []
    for _ in range(n):
        taken = blocked.copy()
        windows: list[Window] = []
        for length in lengths:
            for _try in range(MAX_TRIES):
                start = int(rng.integers(0, n_rows - length + 1))
                if not taken[start : start + length].any():
                    taken[start : start + length] = True
                    windows.append((start, start + length))
                    break
            else:
                raise InsufficientData(
                    f"no room for placebo windows of length {length} in {n_rows} rows"
                )
        values.append(float(estimator(windows)))
    extreme = sum(abs(v) >= abs(real) for v in values)
    return PlaceboResult(real=real, placebo=values, p_value=(1 + extreme) / (n + 1), n=n, seed=seed)


# ------------------------------------------------------------------ circular time-shift (4f)

MIN_SHIFTS = 20  # fewer eligible shifts cannot give p < 0.05


@dataclass(frozen=True)
class ShiftPlaceboResult:
    """Circular time-shift placebo on a regression t (session 4f)."""

    t: float  # the real studentized t of the shifted regressor's coefficient
    beta: float
    se: float
    placebo_t: list[float] = field(repr=False)
    p_value: float
    n: int  # placebo draws
    eligible: int  # shifts allowed: k in [min_shift, rows - min_shift]
    min_shift: int
    seed: int

    def summary(self) -> dict[str, Any]:
        arr = np.asarray(self.placebo_t)
        return {
            "t": self.t,
            "p_value": self.p_value,
            "n": self.n,
            "eligible": self.eligible,
            "min_shift": self.min_shift,
            "seed": self.seed,
            "placebo_t_sd": float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
            "placebo_t_q05": float(np.quantile(arr, 0.05)),
            "placebo_t_q95": float(np.quantile(arr, 0.95)),
        }


def _hac_hc3_t(
    y: np.ndarray, xs: np.ndarray, q: np.ndarray, hz: np.ndarray, lags: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """beta, se, t of the coefficient of each column of ``xs`` in ``y ~ [Z, x]``, by
    Frisch-Waugh-Lovell: ``q`` is an orthonormal basis of the other regressors Z, ``hz`` their
    leverages. The se is the ``hac_hc3`` sandwich of the full regression, exactly: the x row of
    ``(X'X)^-1 X'`` is ``x~' / x~'x~`` and the full leverage is ``hz + x~^2 / x~'x~``."""
    yt = y - q @ (q.T @ y)
    xt = xs - q @ (q.T @ xs)
    ss = np.einsum("ij,ij->j", xt, xt)
    beta = (xt.T @ yt) / ss
    e = yt[:, None] - xt * beta[None, :]
    h = hz[:, None] + xt**2 / ss[None, :]
    u = e / np.clip(1.0 - h, 1e-8, None)
    a = xt * u
    s = np.einsum("ij,ij->j", a, a)
    for lag in range(1, lags + 1):
        w = 1.0 - lag / (lags + 1.0)
        s = s + 2.0 * w * np.einsum("ij,ij->j", a[lag:], a[:-lag])
    se = np.sqrt(np.maximum(s, 0.0)) / ss
    return beta, se, beta / se


def shift_placebo(
    y: np.ndarray,
    x: np.ndarray,
    z: np.ndarray,
    *,
    n: int,
    seed: int,
    lags: int,
    min_shift: int | None = None,
) -> ShiftPlaceboResult:
    """Circular time-shift placebo for the coefficient of ``x`` in the OLS ``y ~ [z, x]``.

    ``z`` holds every other regressor (with the intercept column). Each draw shifts ``x``
    circularly by ``k`` rows, ``k`` in ``[min_shift, rows - min_shift]`` (default
    ``2 * lags``), keeps ``y`` and ``z`` fixed, and computes the same studentized t (``hac_hc3``
    se with ``lags``). ``n`` seeded draws without replacement, or every eligible shift if fewer.
    Two-sided ``p = (1 + #{|t_k| >= |t|}) / (draws + 1)``. Under H0 (``x`` unrelated to the
    residual process, both stationary) the shift keeps each series' distribution and
    autocorrelation and breaks only their alignment. docs/decisions.md "Session 4f methods".
    """
    y = np.asarray(y, dtype=float)
    x = np.asarray(x, dtype=float)
    z = np.asarray(z, dtype=float)
    rows = len(y)
    m = 2 * lags if min_shift is None else min_shift
    m = max(m, 1)
    eligible = rows - 2 * m + 1
    if n < 1:
        raise ValueError("shift_placebo needs n >= 1")
    if eligible < MIN_SHIFTS:
        raise InsufficientData(
            f"{max(eligible, 0)} eligible shifts in {rows} rows (need {MIN_SHIFTS})"
        )
    q, r = np.linalg.qr(z)
    keep = np.abs(np.diag(r)) > 1e-10 * max(1.0, float(np.abs(np.diag(r)).max()))
    q = q[:, keep]
    hz = np.einsum("ij,ij->i", q, q)
    xt0 = x - q @ (q.T @ x)
    if float(xt0 @ xt0) <= 1e-18:
        raise InsufficientData("the regressor has no variation beyond the other regressors")
    beta, se, t = (float(v[0]) for v in _hac_hc3_t(y, x[:, None], q, hz, lags))
    rng = np.random.default_rng(seed)
    shifts = np.arange(m, rows - m + 1)
    if len(shifts) > n:
        shifts = np.sort(rng.choice(shifts, size=n, replace=False))
    xs = np.stack([np.roll(x, int(k)) for k in shifts], axis=1)
    _, _, tk = _hac_hc3_t(y, xs, q, hz, lags)
    extreme = int(np.sum(np.abs(tk) >= abs(t) - 1e-12))
    return ShiftPlaceboResult(
        t=t,
        beta=beta,
        se=se,
        placebo_t=[float(v) for v in tk],
        p_value=(1 + extreme) / (len(shifts) + 1),
        n=len(shifts),
        eligible=eligible,
        min_shift=m,
        seed=seed,
    )
