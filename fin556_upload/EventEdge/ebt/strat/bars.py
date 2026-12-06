"""1-second bars from CME tick trades (Databento 'trades' schema).

Columns per second (UTC, bar start):
  last      last trade price
  ask, bid  price of the last buyer-initiated / seller-initiated trade, forward-filled. Buyers lift the ask,
            sellers hit the bid, so these track the touch without needing quote data.
  mid       (ask + bid) / 2
  buy_vol, sell_vol, n_trades
A second with no trades keeps the last prices (volume 0). Gaps longer than `max_gap_s` (the daily halt) are NaN.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl


def one_second_bars(trades_parquet: str | Path, start=None, end=None, max_gap_s: int = 300) -> pd.DataFrame:
    t = pl.read_parquet(trades_parquet, columns=["ts_event", "side", "price", "size"])
    if start is not None:
        t = t.filter(pl.col("ts_event") >= pd.Timestamp(start).to_pydatetime())
    if end is not None:
        t = t.filter(pl.col("ts_event") < pd.Timestamp(end).to_pydatetime())
    t = t.sort("ts_event").with_columns(sec=pl.col("ts_event").dt.truncate("1s"))
    g = (t.group_by("sec").agg(
        last=pl.col("price").last(),
        ask=pl.col("price").filter(pl.col("side") == "B").last(),
        bid=pl.col("price").filter(pl.col("side") == "A").last(),
        buy_vol=pl.col("size").filter(pl.col("side") == "B").sum(),
        sell_vol=pl.col("size").filter(pl.col("side") == "A").sum(),
        n_trades=pl.len()).sort("sec").to_pandas().set_index("sec"))
    g.index = g.index.tz_convert("UTC")
    grid = pd.date_range(g.index[0], g.index[-1], freq="1s")
    b = g.reindex(grid)
    for c in ("buy_vol", "sell_vol", "n_trades"):
        b[c] = b[c].fillna(0.0)
    # forward-fill prices inside sessions only
    has = g.index.to_series().reindex(grid).notna()
    last_seen = pd.Series(np.where(has, np.arange(len(grid)), np.nan), index=grid).ffill()
    gap = np.arange(len(grid)) - last_seen.values
    for c in ("last", "ask", "bid"):
        b[c] = b[c].ffill()
        b.loc[gap > max_gap_s, c] = np.nan
    # a stale or crossed touch (e.g. one side not traded for a while): fall back to last trade
    bad = (b["ask"] < b["bid"]) | b["ask"].isna() | b["bid"].isna()
    b.loc[bad, ["ask", "bid"]] = np.c_[b.loc[bad, "last"], b.loc[bad, "last"]]
    b["mid"] = (b["ask"] + b["bid"]) / 2
    b.index.name = "ts"
    return b
