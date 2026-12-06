"""The four strategies. Each takes data + one parameter set and returns a trade list (see engine.simulate).

S1 ofi_momentum      1-second, one instrument. Order-flow imbalance (buyer- minus seller-initiated volume over
                     the last N seconds), standardised by its own recent spread. When |z| crosses theta, trade
                     with the flow (mode +1) or against it (mode -1) for H seconds. Optional volatility gate.
S2 pair_reversion    1-second, two instruments (A vs B, e.g. NQ vs ES). Spread = log A - beta * log B, beta from
                     the calibration window. z = deviation from its L-second mean / std. |z| > theta: sell the
                     rich leg, buy the cheap one; exit when |z| < 0.5 or after Hmax seconds. Optional vol gate.
S3 scenario_gap      1-minute. Scenario pricing: beta = futures move per unit change in the outcome probability,
                     estimated online from the event so far. Expected move over the last W minutes = beta * dp;
                     gap = expected - realised. |gap| > kappa * sigma: trade toward the expected price, hold H.
S4 news_reaction     1-minute. News times = scheduled markers (poll closings, race calls) + prediction-market
                     jumps. After k minutes, if the futures moved more than c * sigma, trade with the move
                     (mode +1, continuation) or against it (mode -1, reversal) for H minutes.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .engine import Spec, half_spread, simulate


def _crossings(z: np.ndarray, theta: float) -> np.ndarray:
    a = np.abs(z)
    prev = np.r_[np.inf, a[:-1]]
    return np.flatnonzero((a > theta) & (prev <= theta) & np.isfinite(a))


def _gate(idx: np.ndarray, gate: str | None, hot: np.ndarray | None) -> np.ndarray:
    if gate in (None, "none") or hot is None:
        return idx
    h = hot[idx]
    return idx[h] if gate == "hot" else idx[~h]


# ---------------- S1 ----------------
def ofi_signal(bars: pd.DataFrame, N: int, norm_s: int = 1800) -> np.ndarray:
    imb = (bars["buy_vol"] - bars["sell_vol"]).rolling(N, min_periods=N).sum()
    sd = imb.rolling(norm_s, min_periods=norm_s // 3).std()
    return (imb / sd).values


def ofi_momentum(bars, spec: Spec, N, theta, H, mode, gate=None, hot=None, z_cache=None):
    z = z_cache[N] if z_cache is not None else ofi_signal(bars, N)
    idx = _gate(_crossings(z, theta), gate, hot)
    d = (mode * np.sign(z[idx])).astype(int)
    return simulate(bars["mid"].values, half_spread(bars, spec), idx, d, H, spec, index=bars.index)


# ---------------- S2 ----------------
def pair_beta(bars_a, bars_b, mask) -> float:
    """OLS beta of 1-minute log returns of A on B inside the calibration mask."""
    la = np.log(bars_a["mid"][mask]).resample("1min").last().diff()
    lb = np.log(bars_b["mid"][mask]).resample("1min").last().diff()
    d = pd.concat([la, lb], axis=1).dropna()
    x, y = d.iloc[:, 1].values, d.iloc[:, 0].values
    return float(np.dot(x - x.mean(), y - y.mean()) / np.dot(x - x.mean(), x - x.mean()))


def _next_true(flag: np.ndarray) -> np.ndarray:
    """nxt[i] = smallest j >= i with flag[j] True (len(flag) if none)."""
    n = len(flag)
    nxt = np.full(n + 1, n)
    for i in range(n - 1, -1, -1):
        nxt[i] = i if flag[i] else nxt[i + 1]
    return nxt[:n]


def pair_reversion(bars_a, bars_b, spec_a: Spec, spec_b: Spec, beta, L, theta, Hmax, z_exit=0.5,
                   gate=None, hot=None):
    ma, mb = bars_a["mid"].values, bars_b["mid"].values
    s = pd.Series(np.log(ma) - beta * np.log(mb), index=bars_a.index)
    mu = s.rolling(L, min_periods=L // 2).mean()
    sd = s.rolling(L, min_periods=L // 2).std()
    z = ((s - mu) / sd).values
    entries = _gate(_crossings(z, theta), gate, hot)
    nan = np.isnan(ma) | np.isnan(mb) | np.isnan(z)
    nxt_small = _next_true(np.abs(np.nan_to_num(z, nan=99)) < z_exit)
    nxt_nan = _next_true(nan)
    ha, hb = half_spread(bars_a, spec_a), half_spread(bars_b, spec_b)
    out, busy, n = [], -1, len(ma)
    for i in entries:
        e = i + 1
        if e <= busy or e >= n - 2 or nan[e]:
            continue
        d = -int(np.sign(z[i]))                     # +1 = long spread (long A, short B)
        x = min(nxt_small[e + 1], e + Hmax, n - 1)
        reason = "signal" if x == nxt_small[e + 1] else "time"
        if nxt_nan[e + 1] <= x:
            x, reason = nxt_nan[e + 1] - 1, "halt"
        if x <= e:
            continue
        k = beta * (ma[e] * spec_a.point_value) / (mb[e] * spec_b.point_value)   # B contracts per A contract
        ea, xa = ma[e] + d * ha[e], ma[x] - d * ha[x]
        eb, xb = mb[e] - d * hb[e], mb[x] + d * hb[x]
        pnl = d * (xa - ea) * spec_a.point_value - d * k * (xb - eb) * spec_b.point_value
        fees = spec_a.fee + k * spec_b.fee
        gross_ticks_a = (pnl / spec_a.point_value) / spec_a.tick
        out.append(dict(entry_i=e, exit_i=x, dir=d, size=1.0, hedge_ratio=k, gross_ticks=gross_ticks_a,
                        net_usd=pnl - fees, reason=reason, z_entry=z[i]))
        busy = x
    df = pd.DataFrame(out)
    if len(df):
        df["entry_time"] = bars_a.index[df.entry_i.values]
        df["exit_time"] = bars_a.index[df.exit_i.values]
    return df


# ---------------- S3 ----------------
def online_beta(r_w: pd.Series, dp_w: pd.Series, W: int):
    """Expanding OLS slope of W-minute futures return on W-minute probability change, using only the past.

    The window ending at bar t is fully known at the end of t, so it enters the estimate used from bar t+1 on
    (hence the shift). Overlapping windows: the t-statistic is deflated by sqrt(W) (n / W effective observations).
    """
    ok = r_w.notna() & dp_w.notna()
    x, y = dp_w.where(ok, 0.0), r_w.where(ok, 0.0)
    n = ok.cumsum()
    sx, sy = x.cumsum(), y.cumsum()
    sxx, sxy, syy = (x * x).cumsum(), (x * y).cumsum(), (y * y).cumsum()
    vx = sxx - sx * sx / n
    cxy = sxy - sx * sy / n
    beta = cxy / vx
    resid = (syy - sy * sy / n) - beta * cxy
    se = np.sqrt((resid / (n - 2)).clip(lower=0) / vx)
    t = beta / se * np.sqrt(1.0 / W)
    return beta.shift(1), t.shift(1), n.shift(1)


def scenario_gap(close: pd.Series, p: pd.Series, spec: Spec, W, kappa, H, tmin, trade_mask, min_obs=60):
    lc = np.log(close)
    r_w, dp_w = lc - lc.shift(W), p - p.shift(W)
    beta, t, n = online_beta(r_w, dp_w, W)
    expected = beta * dp_w
    gap = expected - r_w
    sig = lc.diff().rolling(60, min_periods=20).std() * np.sqrt(W)
    cond = (gap.abs() > kappa * sig) & (dp_w.abs() >= 0.01) & (t.abs() >= tmin) & (n >= min_obs) & trade_mask
    idx = np.flatnonzero(cond.values)
    d = np.sign(gap.values[idx]).astype(int)
    return simulate(close.values, np.full(len(close), spec.tick / 2), idx, d, H, spec, index=close.index)


# ---------------- S4 ----------------
def news_times(p: pd.Series, markers, jump: float, lookback: int = 3, min_gap: int = 10, mask=None):
    dp = (p - p.shift(lookback)).abs()
    cand = list(p.index[(dp >= jump).values & (mask if mask is not None else True)])
    for m in markers:
        m = pd.Timestamp(m)
        if m in p.index and (mask is None or mask[p.index.get_loc(m)]):
            cand.append(m)
    cand = sorted(set(cand))
    out, last = [], None
    for c in cand:
        if last is None or (c - last) >= pd.Timedelta(minutes=min_gap):
            out.append(c); last = c
    return out


def news_reaction(close: pd.Series, spec: Spec, news, k, c, H, mode):
    lc = np.log(close)
    sig1 = lc.diff().rolling(60, min_periods=20).std()
    pos = close.index.get_indexer(pd.DatetimeIndex(news))
    idx, d = [], []
    for m in pos:
        if m < 1 or m + k >= len(close):
            continue
        r = lc.iloc[m + k - 1] - lc.iloc[m - 1]
        s = sig1.iloc[m - 1] * np.sqrt(k)
        if np.isnan(r) or np.isnan(s) or abs(r) <= c * s:
            continue
        idx.append(m + k - 1)                     # decided at the end of bar m+k-1, executed at bar m+k
        d.append(int(mode * np.sign(r)))
    return simulate(close.values, np.full(len(close), spec.tick / 2), np.array(idx, dtype=int),
                    np.array(d, dtype=int), H, spec, index=close.index)
