"""Equity bars and factor returns (phase-1.md §1c).

Bars cover US equity hours on weekdays and are stamped at their **close**, so a bar is only visible
once it is complete: with a 13:30–20:00 UTC session that is 14:30, 15:30, ..., 19:30 and a final
half-hour bar at 20:00 (7 bars a day). The first bar of a day carries the overnight move.

For each bar ``t`` and target ``y``:

    r_y,t = sum_d beta_y,d * dp_d,t + sum_f lam_y,f * F_f,t + noise_sd_y * eps

where ``dp_d,t`` is the change in venue A's ``last`` (as published) between the previous bar and
``t``, and ``F`` are the factor returns of the same bar.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import numpy.typing as npt
import pandas as pd

from harness.synthetic.config import SyntheticConfig

FloatArray = npt.NDArray[np.float64]

BAR_VOLUME_MEDIAN = 50_000.0
BAR_VOLUME_SD = 0.4  # log-volume sd
WICK_SCALE = 0.3  # high/low extend by |N| * WICK_SCALE * noise_sd beyond open/close


def bar_times(config: SyntheticConfig) -> list[datetime]:
    """Close times of every equity bar in the timeline."""
    # ASSUMPTION: weekdays only, no exchange holidays (docs/decisions.md).
    out = []
    day = config.start.date()
    while day <= config.end.date():
        if day.weekday() < 5:
            for ts in _session_closes(config, day):
                if config.start < ts <= config.end:
                    out.append(ts)
        day += timedelta(days=1)
    return out


def _session_closes(config: SyntheticConfig, day: date) -> list[datetime]:
    tz = config.start.tzinfo
    open_ = datetime.combine(day, config.session_open, tzinfo=tz)
    close = datetime.combine(day, config.session_close, tzinfo=tz)
    closes = []
    t = open_ + timedelta(hours=1)
    while t < close:
        closes.append(t)
        t += timedelta(hours=1)
    closes.append(close)
    return closes


def shock_bar_index(bars: list[datetime], at: datetime) -> int:
    """The bar that contains ``at``: the first bar closing after it."""
    for i, ts in enumerate(bars):
        if ts > at:
            return i
    raise ValueError(f"no bar closes after {at}")


def simulate_factors(
    config: SyntheticConfig,
    n_bars: int,
    rng: np.random.Generator,
    shock_moves: dict[int, dict[str, float]],
) -> FloatArray:
    """Per-bar factor returns, shape (n_bars, n_factors), with shocks added."""
    chol = np.linalg.cholesky(np.asarray(config.factor_corr, dtype=float))
    sds = np.array([f.sd for f in config.factors])
    out: FloatArray = (rng.standard_normal((n_bars, len(sds))) @ chol.T) * sds
    ids = [f.factor_id for f in config.factors]
    for i, moves in shock_moves.items():
        for fid, move in moves.items():
            out[i, ids.index(fid)] += move
    return out


def simulate_bars(
    config: SyntheticConfig,
    bars: list[datetime],
    dp: FloatArray,
    factors: FloatArray,
    rng: np.random.Generator,
) -> pd.DataFrame:
    """OHLCV bars for every target.

    ``dp`` has shape (n_bars, n_drivers) and ``factors`` (n_bars, n_factors).
    """
    driver_ids = [d.contract_id for d in config.drivers]
    factor_ids = [f.factor_id for f in config.factors]
    frames = []
    for t in config.targets:
        beta = np.array([t.beta.get(d, 0.0) for d in driver_ids])
        lam = np.array([t.lam.get(f, 0.0) for f in factor_ids])
        noise = rng.standard_normal(len(bars)) * t.noise_sd
        ret = dp @ beta + factors @ lam + noise
        close = t.start_price * np.cumprod(1.0 + ret)
        open_ = np.concatenate([[t.start_price], close[:-1]])
        wick_hi = np.abs(rng.standard_normal(len(bars))) * WICK_SCALE * t.noise_sd
        wick_lo = np.abs(rng.standard_normal(len(bars))) * WICK_SCALE * t.noise_sd
        volume = np.floor(
            BAR_VOLUME_MEDIAN * np.exp(BAR_VOLUME_SD * rng.standard_normal(len(bars)))
        )
        frames.append(
            pd.DataFrame(
                {
                    "ts": bars,
                    "ticker": t.ticker,
                    "open": open_,
                    "high": np.maximum(open_, close) * (1.0 + wick_hi),
                    "low": np.minimum(open_, close) * (1.0 - wick_lo),
                    "close": close,
                    "volume": volume,
                }
            )
        )
    df = pd.concat(frames, ignore_index=True)
    df["ts"] = pd.to_datetime(df["ts"], utc=True).astype("datetime64[us, UTC]")
    return df.sort_values(["ts", "ticker"], ignore_index=True)


def factor_table(
    config: SyntheticConfig, bars: list[datetime], factors: FloatArray
) -> pd.DataFrame:
    rows = pd.DataFrame(factors, columns=[f.factor_id for f in config.factors])
    rows["ts"] = pd.to_datetime(bars, utc=True).astype("datetime64[us, UTC]")
    long = rows.melt(id_vars="ts", var_name="factor_id", value_name="value_return")
    return long.sort_values(["ts", "factor_id"], ignore_index=True)
