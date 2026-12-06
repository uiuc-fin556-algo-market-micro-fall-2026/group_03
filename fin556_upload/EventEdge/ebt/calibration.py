"""Calibration of prediction-market prices: does a price of p mean the outcome happens p of the time?

For every settled market in a group, the price at fixed horizons before the market closes (last trade at or before
close - tau, no older than `max_age`) is compared with the result (1 = YES). Per group and horizon:

  - reliability table and diagram: mean price vs realised frequency per price bin, 95% CI from a bootstrap that
    resamples whole events (the brackets of one event are mutually exclusive, so they are not independent)
  - Brier score and its Murphy decomposition: Brier = reliability - resolution + uncertainty
      reliability (lower = better calibrated), resolution (higher = prices separate outcomes), uncertainty = ybar(1-ybar)
  - calibration regression: logit(P(YES)) = a + b * logit(price). b = 1 and a = 0 is perfect; b < 1 means prices are
    too extreme (overconfident), b > 1 too timid.
  - favourite-longshot check: mean (result - price) per bin = average profit per $1 contract of buying YES at the
    price (before fees and spread). Negative for cheap contracts and positive for expensive ones = longshots overpriced.
  - coverage: share of markets with a usable price (untraded markets are dropped, which is a selection effect).
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

BINS = [0, 0.05, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95, 1.0]


def _td(s: str) -> pd.Timedelta:
    return pd.Timedelta(s)


def load_group(root: Path, g: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    meta, trades = [], []
    for d in g["folders"]:
        meta += json.loads((root / d / "markets.json").read_text())
        t = pd.read_csv(root / d / "trades_all.csv", usecols=["ts_utc", "ticker", "yes_price", "size"])
        trades.append(t)
    m = pd.DataFrame(meta).drop_duplicates("ticker")
    m = m[m.result.isin(["yes", "no"])].copy()
    m["y"] = (m.result == "yes").astype(int)
    m["close"] = pd.to_datetime(m.close_time, utc=True, format="ISO8601")
    t = pd.concat(trades)
    t["ts"] = pd.to_datetime(t.ts_utc, utc=True, format="ISO8601")
    t = t[t.ticker.isin(m.ticker)].sort_values("ts")
    return m, t


def prices_at(m: pd.DataFrame, t: pd.DataFrame, tau: pd.Timedelta, max_age: pd.Timedelta) -> pd.DataFrame:
    """Last trade at or before close - tau for every market, if it is no older than max_age."""
    q = m[["ticker", "event_ticker", "y", "close"]].copy()
    q["at"] = q.close - tau
    q = q.sort_values("at")
    tt = t[["ts", "ticker", "yes_price"]].rename(columns={"ts": "at_trade"}).sort_values("at_trade")
    r = pd.merge_asof(q, tt, left_on="at", right_on="at_trade", by="ticker", direction="backward")
    r["age"] = r["at"] - r["at_trade"]
    r["ok"] = r.yes_price.notna() & (r.age <= max_age)
    return r


def murphy(p: np.ndarray, y: np.ndarray) -> dict:
    ybar = y.mean()
    b = pd.cut(p, BINS, include_lowest=True)
    df = pd.DataFrame({"p": p, "y": y, "b": b})
    g = df.groupby("b", observed=True).agg(n=("y", "size"), pm=("p", "mean"), ym=("y", "mean"))
    w = g.n / len(df)
    return dict(brier=float(np.mean((p - y) ** 2)), reliability=float((w * (g.pm - g.ym) ** 2).sum()),
                resolution=float((w * (g.ym - ybar) ** 2).sum()), uncertainty=float(ybar * (1 - ybar)))


def calib_regression(p: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    from sklearn.linear_model import LogisticRegression
    x = np.log(np.clip(p, 0.01, 0.99) / (1 - np.clip(p, 0.01, 0.99))).reshape(-1, 1)
    if len(np.unique(y)) < 2:
        return np.nan, np.nan
    lr = LogisticRegression(C=1e6, max_iter=1000).fit(x, y)
    return float(lr.intercept_[0]), float(lr.coef_[0, 0])


def reliability_table(r: pd.DataFrame, n_boot: int, seed: int = 0) -> pd.DataFrame:
    r = r.assign(b=pd.cut(r.yes_price, BINS, include_lowest=True))
    base = r.groupby("b", observed=True).agg(n=("y", "size"), events=("event_ticker", "nunique"),
                                             mean_price=("yes_price", "mean"), freq=("y", "mean"))
    base["edge_yes"] = base.freq - base.mean_price             # profit per $1 contract buying YES at the price
    rng = np.random.default_rng(seed)
    ev = r.event_ticker.unique()
    groups = {e: g for e, g in r.groupby("event_ticker")}
    boots = []
    for _ in range(n_boot):
        pick = rng.choice(ev, len(ev), replace=True)
        s = pd.concat([groups[e] for e in pick])
        boots.append(s.groupby("b", observed=True).y.mean() - s.groupby("b", observed=True).yes_price.mean())
    B = pd.concat(boots, axis=1)
    base["edge_lo"] = B.quantile(0.025, axis=1)
    base["edge_hi"] = B.quantile(0.975, axis=1)
    base["freq_lo"] = base.mean_price + base.edge_lo
    base["freq_hi"] = base.mean_price + base.edge_hi
    return base.reset_index()


def run_calibration(cfg: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    root = Path(cfg["_data_root"])
    n_boot = cfg.get("n_boot", 500)
    summ, tables = [], []
    for g in cfg["groups"]:
        m, t = load_group(root, g)
        print(f"[{g['id']}] {len(m)} settled markets, {m.event_ticker.nunique()} events, {len(t)} trades")
        for h in g["horizons"]:
            r = prices_at(m, t, _td(h["tau"]), _td(h["max_age"]))
            ok = r[r.ok]
            row = dict(group=g["id"], horizon=h["tau"], max_age=h["max_age"], markets=len(m),
                       priced=len(ok), coverage=len(ok) / len(m), events=ok.event_ticker.nunique(),
                       yes_rate=ok.y.mean() if len(ok) else np.nan)
            if len(ok) >= 20:
                row.update(murphy(ok.yes_price.values, ok.y.values))
                a, b = calib_regression(ok.yes_price.values, ok.y.values)
                row.update(calib_intercept=a, calib_slope=b)
                tb = reliability_table(ok, n_boot).assign(group=g["id"], horizon=h["tau"])
                tables.append(tb)
            summ.append(row)
            ok.assign(group=g["id"], horizon=h["tau"]).to_csv(out / f"prices_{g['id']}_{h['tau'].replace(' ', '')}.csv",
                                                              index=False)
    S, T = pd.DataFrame(summ), pd.concat(tables, ignore_index=True)
    S.to_csv(out / "calibration_summary.csv", index=False)
    T.to_csv(out / "reliability_tables.csv", index=False)
    _plot(T, cfg, out)
    _summary(S, T, cfg, out)
    return dict(summary=S, tables=T)


def _plot(T, cfg, out):
    gids = list(dict.fromkeys(T.group))
    fig, axes = plt.subplots(1, len(gids), figsize=(5.2 * len(gids), 4.8), squeeze=False)
    for ax, gid in zip(axes[0], gids):
        sub = T[T.group == gid]
        for k, hz in enumerate(dict.fromkeys(sub.horizon)):
            s = sub[(sub.horizon == hz) & (sub.n >= 10)]
            ax.errorbar(s.mean_price, s.freq, yerr=[s.freq - s.freq_lo, s.freq_hi - s.freq], fmt="o-", ms=4,
                        lw=1, capsize=2, color=f"C{k}", label=f"{hz} before close")
        ax.plot([0, 1], [0, 1], "k--", lw=0.8)
        ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.set_aspect("equal")
        ax.set_xlabel("market price (probability)"); ax.set_ylabel("realised frequency")
        ax.set_title(gid, fontsize=10); ax.legend(fontsize=7, loc="upper left")
    fig.suptitle("Reliability: points on the diagonal = calibrated (bars: 95% CI, event bootstrap; bins with n >= 10)",
                 fontsize=9)
    fig.tight_layout(); fig.savefig(out / "reliability.png", dpi=140); plt.close(fig)

    fig, axes = plt.subplots(1, len(gids), figsize=(5.2 * len(gids), 3.6), squeeze=False)
    for ax, gid in zip(axes[0], gids):
        sub = T[T.group == gid]
        for k, hz in enumerate(dict.fromkeys(sub.horizon)):
            s = sub[(sub.horizon == hz) & (sub.n >= 10)]
            ax.errorbar(s.mean_price, 100 * s.edge_yes, yerr=[100 * (s.edge_yes - s.edge_lo),
                                                                100 * (s.edge_hi - s.edge_yes)],
                        fmt="o-", ms=4, lw=1, capsize=2, color=f"C{k}", label=hz)
        ax.axhline(0, color="k", lw=0.8); ax.set_xlim(0, 1)
        ax.set_xlabel("market price"); ax.set_ylabel("cents per $1 contract, buying YES")
        ax.set_title(f"{gid}: realised - price", fontsize=10); ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(out / "favourite_longshot.png", dpi=140); plt.close(fig)


def _summary(S, T, cfg, out):
    L = ["# Calibration of Kalshi prices", "",
         "Price = last trade at or before (close - horizon), dropped if older than `max_age`. Result: 1 = YES.",
         "Brier = reliability - resolution + uncertainty (Murphy). Calibration slope b: 1 = calibrated, < 1 = prices "
         "too extreme, > 1 = too timid. `edge_yes` = realised frequency - mean price = cents earned per $1 contract "
         "by buying YES at that price, before fees and spread; CI from a bootstrap over whole events.", "",
         "Caveats: (1) only markets that traded near the horizon are priced (`coverage`); untraded brackets, mostly "
         "far from the money, are left out. (2) With few events (FOMC: 15 meetings) and outcomes that are almost "
         "perfectly separated by price, the calibration slope is unstable and the event bootstrap gives too-narrow "
         "intervals where every draw has frequency 0 or 1; read those groups from the Brier score and the counts.", "",
         "## Summary", "", S.round(4).to_markdown(index=False), ""]
    for (gid, hz), s in T.groupby(["group", "horizon"], sort=False):
        s = s[["b", "n", "events", "mean_price", "freq", "edge_yes", "edge_lo", "edge_hi"]].copy()
        s["b"] = s.b.astype(str)
        L += [f"## {gid}, {hz} before close", "", s.round(3).to_markdown(index=False), ""]
    L += ["Plots: `reliability.png`, `favourite_longshot.png`. Every priced market: `prices_<group>_<horizon>.csv`.", ""]
    (out / "summary.md").write_text("\n".join(L))
