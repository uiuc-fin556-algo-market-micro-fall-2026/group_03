"""Clock alignment of a driver's probability onto a target's bars (phase-4.md §4a).

Driver probabilities are quoted around the clock; target bars exist in market hours only and
are stamped at their close (docs/decisions.md "Equity bars"). For each bar::

    p_close = the latest probability at or before the bar's close
    p_prev  = the latest probability at or before the previous bar's close
    dp      = p_close - p_prev

so the first bar after a night or a weekend carries the whole move made while the market was
closed. A bar is dropped (never set to 0) when either probability is missing: the first bar of
the series, and bars before the first quote. ``dp`` is in probability units (:data:`DP_UNITS`).

The probability of a quote (:func:`probability_series`) is the mid on the venue of record, or
``last`` when a side is missing (the phase-2 rule for open question §16.1).
See docs/decisions.md "Analysis tools".
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import pandas as pd

from harness.core.models import MARKET_BETA_UNITS

DP_UNITS = "probability (0-1); 1.00 = 100 points"
BETA_UNITS = MARKET_BETA_UNITS  # "return per 1.00 change in probability (= 100 points)"


def _utc_index(index: pd.Index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(index)
    if idx.tz is None:
        raise ValueError("probability times need a time zone (UTC)")
    return idx.tz_convert("UTC")


def probability_series(quotes: pd.DataFrame, *, venue: str) -> pd.Series:
    """Probability per quote on ``venue``: mid, else ``last``; quotes with neither are dropped."""
    q = quotes[quotes["venue"] == venue].sort_values("ts", kind="mergesort")
    mid = (q["bid"] + q["ask"]) / 2.0
    p = mid.where(q["bid"].notna() & q["ask"].notna(), q["last"])
    out = pd.Series(p.to_numpy(dtype=float), index=pd.DatetimeIndex(q["ts"]), name="p")
    out = out[out.notna()]
    out.index = _utc_index(out.index)
    return out[~out.index.duplicated(keep="last")]


def align_driver_to_bars(prob: pd.Series, bar_ts: Sequence[datetime] | pd.Index) -> pd.DataFrame:
    """One row per bar with a known Δp: ``ts, p_prev, p_close, dp, gap_hours``.

    ``attrs``: ``dp_units`` and ``dropped_bars`` (bars without both probabilities).
    """
    idx = _utc_index(prob.index)
    p = pd.Series(prob.to_numpy(dtype=float), index=idx).sort_index()
    p = p[~p.index.duplicated(keep="last")]
    bars = pd.DatetimeIndex(pd.to_datetime(list(bar_ts), utc=True)).sort_values()
    close = p.reindex(p.index.union(bars)).ffill().reindex(bars)  # latest at or before each close
    frame = pd.DataFrame(
        {
            "ts": bars,
            "p_prev": close.shift(1).to_numpy(),
            "p_close": close.to_numpy(),
            "gap_hours": (bars.to_series().diff().dt.total_seconds() / 3600.0).to_numpy(),
        }
    )
    frame["dp"] = frame["p_close"] - frame["p_prev"]
    keep = frame["dp"].notna()
    out = frame[keep].reset_index(drop=True)[["ts", "p_prev", "p_close", "dp", "gap_hours"]]
    out.attrs["dp_units"] = DP_UNITS
    out.attrs["dropped_bars"] = int((~keep).sum())
    return out
