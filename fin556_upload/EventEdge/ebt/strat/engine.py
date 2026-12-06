"""Trade simulator and metrics shared by all strategies.

Execution rules (no look-ahead):
  - A signal computed from bar t (information up to the END of bar t) is executed at bar t+1.
  - Buys pay mid + h, sells receive mid - h, where h = max(tick/2, min(proxy half-spread, tick)).
    So every round trip costs at least one tick, plus `fee` USD per contract.
  - One position at a time per strategy and instrument: a new entry waits until the previous trade is closed.
  - A trade is skipped if any bar it needs is inside a market halt (NaN price).
Exit: after `hold` bars, or earlier if a stop of `stop_ticks` against the entry is hit (checked on mid), or
when `exit_fn(i)` returns True (used by mean-reversion strategies).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Spec:
    tick: float
    tick_value: float
    fee: float = 2.5          # USD per contract, round trip

    @property
    def point_value(self):
        return self.tick_value / self.tick


SPECS = {"ES": Spec(0.25, 12.5), "NQ": Spec(0.25, 5.0), "RTY": Spec(0.10, 5.0),
         "ZN": Spec(0.015625, 15.625), "ZB": Spec(0.03125, 31.25), "ZT": Spec(0.00390625, 7.8125)}

# Fees per contract PER SIDE (USD); a round trip pays two sides. `Spec.fee` holds the round-trip total.
#   flat_2.5     the original assumption: $2.5 per round trip on every contract (1.25 per side)
#   none         spread cost only
#   retail_ibkr  IBKR (fixed commission $0.85) + CME/CBOT non-member exchange fee + NFA $0.02, per side:
#                ES / NQ / RTY exchange 1.38 -> 2.25; ZN 0.80 -> 1.67; ZB 0.87 -> 1.74; ZT 0.65 -> 1.52
#                (IBKR fee pages, checked 2026-12-04)
#   member       exchange member rates: NOT verified yet (CME fee schedule), so not filled in
FEES_PER_SIDE = {
    "flat_2.5": {r: 1.25 for r in SPECS},
    "none": {r: 0.0 for r in SPECS},
    "retail_ibkr": {"ES": 2.25, "NQ": 2.25, "RTY": 2.25, "ZN": 1.67, "ZB": 1.74, "ZT": 1.52},
}


def specs_for(profile: str | None = None, flat_round_trip: float | None = None) -> dict:
    """Contract specs with the round-trip fee of a fee profile (or a flat round-trip fee)."""
    from dataclasses import replace
    if profile:
        fees = FEES_PER_SIDE[profile]
        return {r: replace(s, fee=2 * fees[r]) for r, s in SPECS.items()}
    return {r: replace(s, fee=flat_round_trip if flat_round_trip is not None else s.fee) for r, s in SPECS.items()}


def half_spread(bars: pd.DataFrame, spec: Spec) -> np.ndarray:
    if {"ask", "bid"} <= set(bars.columns):
        hs = ((bars["ask"] - bars["bid"]) / 2).clip(lower=0).values
        return np.clip(np.nan_to_num(hs, nan=spec.tick / 2), spec.tick / 2, spec.tick)
    return np.full(len(bars), spec.tick / 2)


def simulate(mid: np.ndarray, hs: np.ndarray, sig_idx: np.ndarray, sig_dir: np.ndarray, hold: int,
             spec: Spec, stop_ticks: float | None = None, exit_fn=None, size: np.ndarray | None = None,
             index=None) -> pd.DataFrame:
    """Simulate single-instrument trades. Returns one row per trade."""
    out = []
    busy_until = -1
    n = len(mid)
    for k, (i, d) in enumerate(zip(sig_idx, sig_dir)):
        e = i + 1
        if e <= busy_until or e >= n - 1 or d == 0:
            continue
        if np.isnan(mid[e]):
            continue
        entry = mid[e] + d * hs[e]
        x = min(e + hold, n - 1)
        reason = "time"
        if stop_ticks is not None or exit_fn is not None:
            for j in range(e + 1, x + 1):
                if np.isnan(mid[j]):
                    x = j - 1; reason = "halt"; break
                if stop_ticks is not None and d * (mid[j] - mid[e]) <= -stop_ticks * spec.tick:
                    x = j; reason = "stop"; break
                if exit_fn is not None and exit_fn(j, d):
                    x = j; reason = "signal"; break
        if np.isnan(mid[x]) or x <= e:
            continue
        exit_ = mid[x] - d * hs[x]
        q = 1.0 if size is None else float(size[k])
        pts = d * (exit_ - entry)
        out.append(dict(entry_i=e, exit_i=x, dir=int(d), size=q, entry_px=entry, exit_px=exit_,
                        gross_ticks=pts / spec.tick, net_usd=q * (pts * spec.point_value - spec.fee),
                        reason=reason))
        busy_until = x
    df = pd.DataFrame(out)
    if index is not None and len(df):
        df["entry_time"] = index[df.entry_i.values]
        df["exit_time"] = index[df.exit_i.values]
    return df


def metrics(trades: pd.DataFrame, min_trades: int = 1) -> dict:
    if trades is None or len(trades) < min_trades:
        return dict(n_trades=0 if trades is None else len(trades), net_usd=0.0, win_rate=np.nan,
                    avg_net_usd=np.nan, t_stat=np.nan, max_dd_usd=np.nan, profit_factor=np.nan)
    p = trades["net_usd"].values
    cum = np.cumsum(p)
    dd = (np.maximum.accumulate(np.r_[0, cum])[1:] - cum).max()
    sd = p.std(ddof=1) if len(p) > 1 else np.nan
    pos, neg = p[p > 0].sum(), -p[p < 0].sum()
    return dict(n_trades=len(p), net_usd=float(p.sum()), win_rate=float((p > 0).mean()),
                avg_net_usd=float(p.mean()), avg_gross_ticks=float(trades["gross_ticks"].mean()),
                t_stat=float(p.mean() / sd * np.sqrt(len(p))) if sd and sd > 0 else np.nan,
                max_dd_usd=float(dd), profit_factor=float(pos / neg) if neg > 0 else np.inf)


def window_mask(index: pd.DatetimeIndex, window) -> np.ndarray:
    a, b = (pd.Timestamp(x) for x in window)
    a = a.tz_localize("UTC") if a.tzinfo is None else a
    b = b.tz_localize("UTC") if b.tzinfo is None else b
    return (index >= a) & (index < b)


def objective(m: dict, min_trades: int) -> float:
    """Calibration score: t-statistic of mean net P&L per trade (penalises luck from few trades)."""
    if m["n_trades"] < min_trades or np.isnan(m.get("t_stat", np.nan)):
        return -np.inf
    return m["t_stat"]
