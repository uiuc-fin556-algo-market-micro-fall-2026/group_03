"""Event study after factor adjustment (phase-4.md §4a).

The factor model ``r = a + sum lam_f F_f`` is fitted by OLS on the ``estimation_bars`` bars just
before the event window. The event window is the first ``event_bars`` bars stamped at or after
the event time. Abnormal return ``AR_t = r_t - (a + lam . F_t)``; ``CAR`` is their sum, with
``se = sd(residuals) * sqrt(event_bars)`` (ASSUMPTION: parameter uncertainty ignored) and a
two-sided t-test with the estimation degrees of freedom. Returns are simple returns per bar.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

from harness.quant.regression import InsufficientData


@dataclass(frozen=True)
class EventStudyResult:
    car: float
    se: float
    t: float
    p_value: float
    n_estimation: int
    estimation_start: pd.Timestamp
    estimation_end: pd.Timestamp
    event_start: pd.Timestamp
    event_end: pd.Timestamp
    abnormal: list[tuple[pd.Timestamp, float]]
    units: str = "simple return over the event window"

    def summary(self) -> dict[str, Any]:
        return {
            "car": self.car,
            "se": self.se,
            "t": self.t,
            "p_value": self.p_value,
            "units": self.units,
            "n_estimation": self.n_estimation,
            "estimation_start": self.estimation_start.isoformat(),
            "estimation_end": self.estimation_end.isoformat(),
            "event_start": self.event_start.isoformat(),
            "event_end": self.event_end.isoformat(),
            "abnormal": [{"ts": t.isoformat(), "ar": a} for t, a in self.abnormal],
        }


def event_study(
    returns: pd.Series,
    factors: pd.DataFrame,
    event_ts: datetime | pd.Timestamp,
    *,
    estimation_bars: int = 70,
    event_bars: int = 3,
) -> EventStudyResult:
    data = pd.concat([returns.rename("__r"), factors], axis=1, join="inner").dropna().sort_index()
    at = pd.Timestamp(event_ts)
    if at.tzinfo is None:
        raise ValueError("event_ts needs a time zone (UTC)")
    after = data[data.index >= at]
    if len(after) < event_bars:
        raise InsufficientData(f"only {len(after)} bars at or after the event")
    window = after.iloc[:event_bars]
    before = data[data.index < window.index[0]]
    if len(before) < estimation_bars:
        raise InsufficientData(
            f"{len(before)} estimation bars before the event, need {estimation_bars}"
        )
    est = before.iloc[-estimation_bars:]
    cols = list(factors.columns)
    fit = sm.OLS(est["__r"], sm.add_constant(est[cols], has_constant="add")).fit()
    pred = fit.predict(sm.add_constant(window[cols], has_constant="add"))
    ar = window["__r"] - pred
    sd = float(np.std(np.asarray(fit.resid), ddof=len(cols) + 1))
    se = sd * float(np.sqrt(event_bars))
    car = float(ar.sum())
    t = car / se if se > 0 else float("inf")
    p = float(2 * stats.t.sf(abs(t), df=estimation_bars - len(cols) - 1))
    return EventStudyResult(
        car=car,
        se=se,
        t=t,
        p_value=p,
        n_estimation=len(est),
        estimation_start=est.index[0],
        estimation_end=est.index[-1],
        event_start=window.index[0],
        event_end=window.index[-1],
        abnormal=[(ts, float(v)) for ts, v in ar.items()],
    )
