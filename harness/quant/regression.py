"""Factor regression with HAC standard errors (phase-4.md §4a; design §9 step 2)::

    r_t = a + beta * dp_t + sum_f lam_f * F_f,t + e_t

OLS with an intercept and Newey-West (HAC) standard errors, ``maxlags`` from the rule
``floor(4 (n / 100) ** (2/9))`` unless given. ``beta`` is in :data:`BETA_UNITS`: return per 1.00
change in probability (= 100 points). Rows are aligned on time (inner join); ``exclude`` drops
rows (e.g. confounded bars). See docs/decisions.md "Analysis tools".
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
import statsmodels.api as sm

from harness.quant.align import BETA_UNITS


class InsufficientData(ValueError):
    """Too few rows (or no variation) for the requested estimate."""


def newey_west_lags(n: int) -> int:
    return int(math.floor(4 * (max(n, 0) / 100) ** (2 / 9))) if n > 1 else 0


@dataclass(frozen=True)
class RegressionResult:
    beta: float
    se: float
    t: float
    p_value: float
    n: int
    excluded: int
    intercept: float
    loadings: dict[str, float]
    loading_se: dict[str, float]
    r2: float
    hac_lags: int
    residuals: pd.Series = field(repr=False)
    beta_units: str = BETA_UNITS

    def summary(self) -> dict[str, Any]:
        """JSON-native numbers (no residual series)."""
        return {
            "beta": self.beta,
            "se": self.se,
            "t": self.t,
            "p_value": self.p_value,
            "beta_units": self.beta_units,
            "n": self.n,
            "excluded": self.excluded,
            "intercept": self.intercept,
            "loadings": dict(self.loadings),
            "loading_se": dict(self.loading_se),
            "r2": self.r2,
            "hac_lags": self.hac_lags,
        }


def _design(
    returns: pd.Series, dp: pd.Series, factors: pd.DataFrame, exclude: pd.Series | None
) -> tuple[pd.DataFrame, int]:
    data = pd.concat(
        [returns.rename("__r"), dp.rename("__dp"), factors], axis=1, join="inner"
    ).dropna()
    excluded = 0
    if exclude is not None:
        mask = exclude.reindex(data.index, fill_value=False).astype(bool)
        excluded = int(mask.sum())
        data = data[~mask]
    return data, excluded


def factor_regression(
    returns: pd.Series,
    dp: pd.Series,
    factors: pd.DataFrame,
    *,
    exclude: pd.Series | None = None,
    hac_lags: int | None = None,
) -> RegressionResult:
    data, excluded = _design(returns, dp, factors, exclude)
    k = 2 + factors.shape[1]
    if len(data) < k + 3:
        raise InsufficientData(f"{len(data)} rows for {k} parameters")
    if float(data["__dp"].std()) == 0.0:
        raise InsufficientData("dp has no variation in these rows")
    x = sm.add_constant(data[["__dp", *factors.columns]], has_constant="add")
    lags = newey_west_lags(len(data)) if hac_lags is None else hac_lags
    fit = sm.OLS(data["__r"], x).fit(cov_type="HAC", cov_kwds={"maxlags": lags})
    params, bse, tv, pv = fit.params, fit.bse, fit.tvalues, fit.pvalues
    return RegressionResult(
        beta=float(params["__dp"]),
        se=float(bse["__dp"]),
        t=float(tv["__dp"]),
        p_value=float(pv["__dp"]),
        n=len(data),
        excluded=excluded,
        intercept=float(params["const"]),
        loadings={c: float(params[c]) for c in factors.columns},
        loading_se={c: float(bse[c]) for c in factors.columns},
        r2=float(fit.rsquared),
        hac_lags=lags,
        residuals=pd.Series(np.asarray(fit.resid), index=data.index, name="residual"),
    )
