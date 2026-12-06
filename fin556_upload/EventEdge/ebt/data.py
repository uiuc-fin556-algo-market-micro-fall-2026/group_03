"""Loading and aligning raw data into one minute-by-minute panel.

Panel convention (pandas DataFrame, index = UTC timestamp of the bar START, regular grid):
  {sym}_close, {sym}_high, {sym}_low   CME prices in [t, t+1 bar); NaN while the market is halted
  {sym}_volume                         contracts traded in the bar
  {sig}_p      prediction-market probability at the end of the bar (forward-filled)
  {sig}_n      number of prediction-market trades in the bar
  {sig}_vol    contracts traded in the bar
  {sig}_tflow  taker flow in the bar: + = takers buying the outcome, - = selling it (contracts)
  sp_median    (optional) S&P 500 level implied by Kalshi above/below markets, P(index >= K) = 0.5
Every value in row t is known at time t + 1 bar, never earlier.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl
import yaml


def load_config(path: str | Path, data_root: str | Path | None = None) -> dict:
    path = Path(path).resolve()
    cfg = yaml.safe_load(path.read_text())
    # default data root: the folder that contains event_backtest/
    cfg["_data_root"] = Path(data_root).resolve() if data_root else path.parent.parent.parent
    cfg["_config_path"] = str(path)
    return cfg


def _ts(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


def _read_trades(f: Path) -> pl.DataFrame:
    t = pl.read_csv(f, infer_schema_length=0)
    return t.with_columns(
        pl.col("ts_utc").str.to_datetime(time_zone="UTC", strict=False),
        pl.col("yes_price").cast(pl.Float64), pl.col("size").cast(pl.Float64))


def load_kalshi_signals(cfg: dict) -> pd.DataFrame:
    """Per-bar probability, trade count, volume and taker flow for each configured signal."""
    root = cfg["_data_root"]
    bar = cfg["data"]["bar"]
    trades = _read_trades(root / cfg["data"]["kalshi_trades"])
    out = {}
    for name, spec in cfg["signals"].items():
        legs = [(tk, 1) for tk in spec.get("long", [])] + [(tk, -1) for tk in spec.get("inverse", [])]
        ps, agg = [], None
        for tk, sgn in legs:
            leg = trades.filter(pl.col("ticker") == tk)
            if leg.height == 0:
                continue
            p = pl.col("yes_price") if sgn == 1 else 1 - pl.col("yes_price")
            # taker buys YES on a long leg (or NO on an inverse leg) = buying the outcome
            flow = pl.when(pl.col("taker_side") == "yes").then(pl.col("size")).otherwise(-pl.col("size")) * sgn
            # p per bar: last trade (default) or volume-weighted average of the bar's trades, which damps the
            # bid-ask bounce of single trades (config data.p_method: last | vwap)
            p_agg = (pl.col("p").last() if cfg["data"].get("p_method", "last") == "last"
                     else (pl.col("p") * pl.col("size")).sum() / pl.col("size").sum())
            g = (leg.sort("ts_utc").with_columns(p=p, flow=flow)
                 .group_by_dynamic("ts_utc", every=bar)
                 .agg(p=p_agg, n=pl.len(), vol=pl.col("size").sum(), tflow=pl.col("flow").sum())
                 .to_pandas().set_index("ts_utc"))
            ps.append(g["p"])
            g = g[["n", "vol", "tflow"]]
            agg = g if agg is None else agg.add(g, fill_value=0)
        if not ps:
            continue
        out[f"{name}_p"] = pd.concat(ps, axis=1).mean(axis=1)   # average both sides when both traded
        for c in ("n", "vol", "tflow"):
            out[f"{name}_{c}"] = agg[c]
    df = pd.DataFrame(out).sort_index()
    df.index = df.index.tz_convert("UTC")
    return df


def load_sp_implied(cfg: dict, grid: pd.DatetimeIndex) -> pd.Series | None:
    """Kalshi 'S&P 500 at or above K' markets -> implied median level, per bar.

    At each bar take the last traded price of every strike (stale for at most `max_age_min`), force
    P(>=K) to fall with K (isotonic fit), and interpolate the strike where P = 0.5.
    """
    spec = cfg["data"].get("sp_implied")
    if not spec:
        return None
    from sklearn.isotonic import IsotonicRegression
    root = cfg["_data_root"]
    meta = json.loads((root / spec["markets"]).read_text())
    strikes = {m["ticker"]: m["floor_strike"] for m in meta
               if m.get("event_ticker") == spec["event"] and m.get("floor_strike") is not None}
    t = _read_trades(root / spec["trades"]).filter(pl.col("ticker").is_in(list(strikes))).to_pandas()
    last = (t.set_index("ts_utc").groupby("ticker")["yes_price"].resample(cfg["data"]["bar"].replace("m", "min"))
            .last().unstack(0))
    last = last.reindex(last.index.union(grid)).sort_index()
    last = last.ffill(limit=spec.get("max_age_min", 60)).reindex(grid)
    K = np.array([strikes[c] for c in last.columns], dtype=float)
    order = np.argsort(K)
    K, vals = K[order], last.values[:, order]
    iso = IsotonicRegression(increasing=False, y_min=0, y_max=1)
    med = np.full(len(grid), np.nan)
    for i in range(len(grid)):
        m = ~np.isnan(vals[i])
        if m.sum() < 4:
            continue
        p = iso.fit_transform(K[m], vals[i, m])
        k = K[m]
        if p[0] < 0.5 or p[-1] > 0.5:
            continue
        j = int(np.argmax(p <= 0.5))
        if j == 0 or p[j - 1] == p[j]:
            med[i] = k[j]
        else:
            med[i] = k[j - 1] + (0.5 - p[j - 1]) * (k[j] - k[j - 1]) / (p[j] - p[j - 1])
    return pd.Series(med, index=grid, name="sp_median")


def load_cme_bars(cfg: dict, symbols: list[str] | None = None) -> pd.DataFrame:
    root = cfg["_data_root"]
    symbols = symbols or list(cfg["instruments"])
    cols = {}
    for s in symbols:
        f = root / cfg["data"]["cme_ohlcv"].format(symbol=s)
        d = pl.read_parquet(f).select("ts_event", "close", "high", "low", "volume").to_pandas().set_index("ts_event")
        d.index = d.index.tz_convert("UTC")
        for c in ("close", "high", "low"):
            cols[f"{s}_{c}"] = d[c]
        cols[f"{s}_volume"] = d["volume"].astype(float)
    return pd.DataFrame(cols).sort_index()


def build_panel(cfg: dict) -> pd.DataFrame:
    """Align CME bars and Kalshi signals on one regular grid over the config window."""
    start, end = _ts(cfg["window"]["start"]), _ts(cfg["window"]["end"])
    freq = cfg["data"]["bar"].replace("m", "min")
    grid = pd.date_range(start, end, freq=freq, inclusive="left")

    cme = load_cme_bars(cfg)
    k = load_kalshi_signals(cfg)

    panel = pd.DataFrame(index=grid)
    for c in cme.columns:
        s = cme[c].reindex(grid)
        if c.endswith("_volume"):
            s = s.fillna(0.0)
        panel[c] = s
    # A bar with no CME trade inside an open session: carry the last price for up to 3 bars.
    # Longer gaps (daily halt, weekend) stay NaN so returns across them are never used.
    for c in [c for c in panel if c.endswith(("_close", "_high", "_low"))]:
        s = panel[c]
        na = s.isna()
        run_id = (~na).cumsum()
        run_len = na.groupby(run_id).transform("sum")
        short_gap = na & (run_len <= 3)
        panel[c] = s.where(~short_gap, s.ffill())

    # Kalshi: use history before the window as warm-up, then forward-fill (last traded price).
    kp = k[[c for c in k if c.endswith("_p")]]
    last_trade = {c: kp[c].last_valid_index() for c in kp}
    kp = kp.reindex(kp.index.union(grid)).sort_index().ffill().reindex(grid)
    # after a market's last trade (closed / settled) the probability is no longer a live price: stop carrying it
    # (opt-in, config data.stop_after_last_trade; the earlier backtests keep carrying it)
    if cfg.get("data", {}).get("stop_after_last_trade", False):
        for c, t in last_trade.items():
            if t is not None:
                kp.loc[kp.index > t, c] = np.nan
    kn = k[[c for c in k if c.endswith(("_n", "_vol", "_tflow"))]].reindex(grid).fillna(0.0)
    panel = panel.join(kp).join(kn)
    sp = load_sp_implied(cfg, grid)
    if sp is not None:
        panel["sp_median"] = sp
    panel.index.name = "ts"
    return panel


def load_book_features(cfg: dict) -> pd.DataFrame:  # superseded by ebt/backtest_book.py (kind: book configs)
    raise NotImplementedError("Use kind: book configs (ebt/backtest_book.py).")
