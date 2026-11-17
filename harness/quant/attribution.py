"""Market attribution: design §9 step 2's three-condition rule (phase-4.md §4b). Pure code.

For one target and one driver, on the history up to ``as_of`` (``dp`` in probability units,
1.00 = 100 points; beta = return per 1.00 change in probability):

1. **move past threshold:** the triggering move ``|move_pts| >= min_move_pts``;
2. **residual significant:** the factor regression's beta has ``p < alpha`` after factor controls,
   confounded bars excluded (:func:`harness.quant.confound.flag_confounded`);
3. **placebo clear:** the real event-window statistic is extreme against random windows:
   placebo ``p < alpha``. The statistic is the signed abnormal return per event window
   (:func:`signed_abnormal_statistic`); event windows are the non-confounded bars whose ``|dp|``
   reaches ``min_move_pts``, each ``window_bars`` long.

All three -> ``passed``. Otherwise ``no_detectable_market_evidence`` (not "no effect"), with the
conditions that failed. Too little history, no qualifying event window, or no variation ->
``insufficient_data``. Beta and se are kept as diagnostics whatever the status.
See docs/decisions.md "Market attributor".
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
import pandas as pd

from harness.quant.align import BETA_UNITS
from harness.quant.confound import ConfoundFlag, flag_confounded
from harness.quant.placebo import placebo_test
from harness.quant.regression import InsufficientData, SeMethod, factor_regression

AttributionStatus = Literal["passed", "no_detectable_market_evidence", "insufficient_data"]
CONDITIONS = ("move_past_threshold", "residual_significant", "placebo_clear")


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
    placebo_real: float | None = None
    note: str | None = None
    beta_units: str = BETA_UNITS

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
    window_bars: int,
    placebo_n: int,
    seed: int,
    hac_lags: int | None = None,
    se_method: SeMethod = "hac_hc3",
) -> Attribution:
    common = returns.index.intersection(dp.index).intersection(factors.index)
    returns, dp, factors = returns.loc[common], dp.loc[common], factors.loc[common]
    moved = abs(move_pts) + 1e-9 >= min_move_pts
    conf = flag_confounded(
        dp, factors, min_move_pts=min_move_pts, confound_factor_sd=confound_factor_sd
    )
    base: dict[str, Any] = {"move_pts": float(move_pts), "excluded": conf.flags}

    def insufficient(note: str, **extra: Any) -> Attribution:
        conds = {"move_past_threshold": moved, "residual_significant": None, "placebo_clear": None}
        return Attribution(
            status="insufficient_data", conditions=conds, failed=[], note=note, **base, **extra
        )

    try:
        reg = factor_regression(
            returns, dp, factors, exclude=conf.mask, hac_lags=hac_lags, se_method=se_method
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
    }
    mask = conf.mask.reindex(dp.index, fill_value=False).to_numpy(dtype=bool)
    blocked = {int(i) for i in np.flatnonzero(mask)}
    d = dp.to_numpy()
    windows = event_windows(d, min_move_pts=min_move_pts, window_bars=window_bars, blocked=blocked)
    if not windows:
        return insufficient("no non-confounded bar with a move past the threshold yet", **numbers)
    ar = abnormal_returns(returns, factors, ~mask)
    try:
        pl = placebo_test(
            len(d),
            signed_abnormal_statistic(d, ar),
            windows,
            n=placebo_n,
            seed=seed,
            exclude=blocked,
        )
    except InsufficientData as exc:
        return insufficient(f"placebo: {exc}", **numbers)
    conds: dict[str, bool | None] = {
        "move_past_threshold": moved,
        "residual_significant": reg.p_value < alpha,
        "placebo_clear": pl.p_value < alpha,
    }
    failed = [c for c in CONDITIONS if not conds[c]]
    return Attribution(
        status="passed" if not failed else "no_detectable_market_evidence",
        conditions=conds,
        failed=failed,
        n_windows=len(windows),
        window_starts=[pd.Timestamp(dp.index[a]) for a, _ in windows],
        placebo_p=pl.p_value,
        placebo_n=pl.n,
        placebo_real=pl.real,
        **base,
        **numbers,
    )
