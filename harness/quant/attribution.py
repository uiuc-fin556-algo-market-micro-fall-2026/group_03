"""Market attribution: design §9 step 2's three-condition rule (phase-4.md §4b, session 4f).
Pure code.

For one target and one driver, on the history up to ``as_of`` (``dp`` in probability units,
1.00 = 100 points; beta = return per 1.00 change in probability), in **one regression with every
driver** (the other drivers' ``dp`` as ``controls``, 4f) and the factors:

1. **move past threshold:** the triggering move ``|move_pts| >= min_move_pts``;
2. **residual significant:** the regression's beta has ``p < alpha`` (HAC, normal p), confounded
   bars excluded (:func:`harness.quant.confound.flag_confounded`, the union over the drivers);
3. **placebo clear:** the circular time-shift placebo (4f): the regression's t against the t's
   with the driver's ``dp`` shifted in time, placebo ``p < alpha``
   (:func:`harness.quant.placebo.shift_placebo`). Until 4e this was an event-window statistic.

All three -> ``passed``. Otherwise ``no_detectable_market_evidence`` (not "no effect"), with the
conditions that failed. Too little history, no variation, or too few eligible shifts ->
``insufficient_data``. Beta and se are kept as diagnostics whatever the status.
See docs/decisions.md "Market attributor" and "Session 4f methods".
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
import pandas as pd

from harness.quant.align import BETA_UNITS
from harness.quant.confound import ConfoundFlag, flag_confounded
from harness.quant.placebo import shift_placebo
from harness.quant.regression import InsufficientData, SeMethod, factor_regression

AttributionStatus = Literal["passed", "no_detectable_market_evidence", "insufficient_data"]
CONDITIONS = ("move_past_threshold", "residual_significant", "placebo_clear")
PLACEBO_METHOD = "circular_shift"  # session 4f; was event windows (4b)


def abnormal_returns(returns: pd.Series, factors: pd.DataFrame, keep: np.ndarray) -> np.ndarray:
    """Returns minus a factor model without dp, fitted by OLS on the ``keep`` rows."""
    x = np.column_stack([np.ones(len(factors)), factors.to_numpy()])
    y = returns.to_numpy()
    coef, *_ = np.linalg.lstsq(x[keep], y[keep], rcond=None)
    out: np.ndarray = y - x @ coef
    return out


def event_windows(
    dp: np.ndarray, *, min_move_pts: float, window_bars: int, blocked: set[int]
) -> list[tuple[int, int]]:
    """Non-overlapping windows starting at bars whose |dp| reaches the trigger (none blocked)."""
    big = np.abs(dp) * 100.0 >= min_move_pts - 1e-9
    out: list[tuple[int, int]] = []
    for s in (int(i) for i in np.flatnonzero(big)):
        if s in blocked or s + window_bars > len(dp):
            continue
        if all(s >= e for _, e in out):
            out.append((s, s + window_bars))
    return out


def signed_abnormal_statistic(
    dp: np.ndarray, ar: np.ndarray
) -> Callable[[list[tuple[int, int]]], float]:
    """Mean over windows of ``sign(sum dp) * sum AR``: the placebo statistic (4a ASSUMPTION)."""

    def stat(windows: list[tuple[int, int]]) -> float:
        return float(np.mean([np.sign(dp[a:b].sum()) * ar[a:b].sum() for a, b in windows]))

    return stat


@dataclass(frozen=True)
class Attribution:
    status: AttributionStatus
    conditions: dict[str, bool | None]
    failed: list[str]
    move_pts: float
    beta: float | None = None
    se: float | None = None
    t: float | None = None
    p_value: float | None = None
    n: int = 0
    se_method: str | None = None
    hac_lags: int | None = None
    n_windows: int = 0
    window_starts: list[pd.Timestamp] = field(default_factory=list)
    excluded: list[ConfoundFlag] = field(default_factory=list)
    placebo_p: float | None = None
    placebo_n: int = 0
    placebo_real: float | None = None  # the real statistic (4f: the regression t)
    note: str | None = None
    beta_units: str = BETA_UNITS
    placebo_method: str = PLACEBO_METHOD
    placebo_eligible: int = 0  # eligible shifts
    placebo_min_shift: int = 0
    controls: list[str] = field(default_factory=list)  # the other drivers in the regression
    control_betas: dict[str, float] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def summary(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "conditions": dict(self.conditions),
            "failed": list(self.failed),
            "move_pts": self.move_pts,
            "beta": self.beta,
            "se": self.se,
            "t": self.t,
            "p_value": self.p_value,
            "beta_units": self.beta_units,
            "n": self.n,
            "se_method": self.se_method,
            "hac_lags": self.hac_lags,
            "n_windows": self.n_windows,
            "window_starts": [t.isoformat() for t in self.window_starts],
            "excluded_windows": [f.summary() for f in self.excluded],
            "placebo_p": self.placebo_p,
            "placebo_n": self.placebo_n,
            "placebo_real": self.placebo_real,
            "placebo_method": self.placebo_method,
            "placebo_eligible": self.placebo_eligible,
            "placebo_min_shift": self.placebo_min_shift,
            "controls": list(self.controls),
            "control_betas": dict(self.control_betas),
            "note": self.note,
        }


def attribute(
    returns: pd.Series,
    dp: pd.Series,
    factors: pd.DataFrame,
    *,
    move_pts: float,
    min_move_pts: float,
    alpha: float,
    confound_factor_sd: float,
    placebo_n: int,
    seed: int,
    controls: pd.DataFrame | None = None,
    hac_lags: int | None = None,
    se_method: SeMethod = "hac_hc3",
    waive_move: bool = False,
) -> Attribution:
    """The three conditions for ``dp``'s beta (session 4f methods, docs/decisions.md).

    ``waive_move`` (7c v2, opening pass only): ``passed`` needs conditions 2 and 3; condition 1
    is still computed and recorded.

    ``controls``: the other drivers' ``dp`` (columns named by contract id), estimated in the same
    regression so correlated drivers do not absorb each other's effect. Confounded bars are the
    union over ``dp`` and every control. Condition 3 is the circular time-shift placebo on the
    regression's t (:func:`harness.quant.placebo.shift_placebo`).
    """
    ctrl = controls if controls is not None else pd.DataFrame(index=dp.index)
    common = returns.index.intersection(dp.index).intersection(factors.index)
    common = common.intersection(ctrl.index)
    returns, dp, factors, ctrl = (
        returns.loc[common],
        dp.loc[common],
        factors.loc[common],
        ctrl.loc[common],
    )
    moved = abs(move_pts) + 1e-9 >= min_move_pts
    flags: dict[pd.Timestamp, ConfoundFlag] = {}
    mask = pd.Series(False, index=common)
    for series in [dp, *(ctrl[c] for c in ctrl.columns)]:
        conf = flag_confounded(
            series, factors, min_move_pts=min_move_pts, confound_factor_sd=confound_factor_sd
        )
        mask = mask | conf.mask.reindex(common, fill_value=False).astype(bool)
        for f in conf.flags:
            flags.setdefault(f.ts, f)
    excluded = [flags[t] for t in sorted(flags)]
    base: dict[str, Any] = {
        "move_pts": float(move_pts),
        "excluded": excluded,
        "controls": [str(c) for c in ctrl.columns],
    }

    def insufficient(note: str, **extra: Any) -> Attribution:
        conds = {"move_past_threshold": moved, "residual_significant": None, "placebo_clear": None}
        return Attribution(
            status="insufficient_data", conditions=conds, failed=[], note=note, **base, **extra
        )

    regressors = pd.concat([factors, ctrl], axis=1)
    try:
        reg = factor_regression(
            returns, dp, regressors, exclude=mask, hac_lags=hac_lags, se_method=se_method
        )
    except InsufficientData as exc:
        return insufficient(f"regression: {exc}")
    numbers: dict[str, Any] = {
        "beta": reg.beta,
        "se": reg.se,
        "t": reg.t,
        "p_value": reg.p_value,
        "n": reg.n,
        "se_method": reg.se_method,
        "hac_lags": reg.hac_lags,
        "control_betas": {str(c): reg.loadings[c] for c in ctrl.columns},
    }
    data = pd.concat([returns.rename("__r"), dp.rename("__dp"), regressors], axis=1).dropna()
    data = data[~mask.reindex(data.index, fill_value=False)]
    z = np.column_stack([np.ones(len(data)), data[list(regressors.columns)].to_numpy()])
    try:
        pl = shift_placebo(
            data["__r"].to_numpy(),
            data["__dp"].to_numpy(),
            z,
            n=placebo_n,
            seed=seed,
            lags=reg.hac_lags,
        )
    except InsufficientData as exc:
        return insufficient(f"placebo: {exc}", **numbers)
    conds: dict[str, bool | None] = {
        "move_past_threshold": moved,
        "residual_significant": reg.p_value < alpha,
        "placebo_clear": pl.p_value < alpha,
    }
    # 7c v2: the opening pass waives the move condition (it is still recorded as is)
    failed = [c for c in CONDITIONS if not conds[c] and not (waive_move and c == CONDITIONS[0])]
    return Attribution(
        status="passed" if not failed else "no_detectable_market_evidence",
        conditions=conds,
        failed=failed,
        placebo_p=pl.p_value,
        placebo_n=pl.n,
        placebo_real=pl.t,
        placebo_eligible=pl.eligible,
        placebo_min_shift=pl.min_shift,
        **base,
        **numbers,
    )
