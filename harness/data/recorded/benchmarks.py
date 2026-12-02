"""Daily benchmark bars -> canonical ``factors`` (daily close-to-close price returns).

Each factor's return for a date is stamped at that series' official close in exchange time
(``stamp_time``), converted to UTC. The first date of each series has no previous close and is
dropped. Rows listed in ``drop_rows`` (e.g. a row on a market holiday) are removed before returns
are computed, and reported.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from harness.data.recorded.config import BenchmarksConfig
from harness.data.recorded.equity import stamp
from harness.data.recorded.kalshi import RecordedDataError

BENCH_COLUMNS = ["symbol", "date", "close"]


@dataclass
class FactorStats:
    dropped: list[str] = field(default_factory=list)  # "symbol date: reason"
    days_per_factor: dict[str, int] = field(default_factory=dict)


def read_benchmarks(raw: bytes | Any) -> pd.DataFrame:
    src = io.BytesIO(raw) if isinstance(raw, bytes) else raw
    df = pd.read_csv(src, usecols=BENCH_COLUMNS, dtype={"symbol": str, "date": str})
    df["close"] = pd.to_numeric(df["close"], errors="raise").astype(float)
    if (df["close"] <= 0).any():
        raise RecordedDataError("benchmark closes must be positive")
    return df


def factor_returns(
    files: dict[str, pd.DataFrame], cfg: BenchmarksConfig
) -> tuple[pd.DataFrame, FactorStats]:
    stats = FactorStats()
    frames = []
    for f in cfg.factors:
        df = files[f.file]
        s = df[df["symbol"] == f.symbol].copy()
        if s.empty:
            raise RecordedDataError(f"{f.symbol}: not in {f.file}")
        for d in cfg.drop_rows:
            if d.symbol == f.symbol:
                hit = s["date"] == d.date
                if not hit.any():
                    raise RecordedDataError(f"drop_rows: no {d.symbol} row on {d.date}")
                stats.dropped.append(f"{d.symbol} {d.date}: {d.reason}")
                s = s[~hit]
        if s["date"].duplicated().any():
            raise RecordedDataError(f"{f.symbol}: duplicate dates")
        s = s.sort_values("date")
        s["value_return"] = s["close"].pct_change()
        s = s.iloc[1:]
        s["ts"] = [stamp(d, f.stamp_time, cfg.exchange_tz) for d in s["date"]]
        s["factor_id"] = f.factor_id
        stats.days_per_factor[f.factor_id] = len(s)
        frames.append(s[["ts", "factor_id", "value_return"]])
    out = pd.concat(frames, ignore_index=True)
    return out.sort_values(["ts", "factor_id"], kind="mergesort").reset_index(drop=True), stats
