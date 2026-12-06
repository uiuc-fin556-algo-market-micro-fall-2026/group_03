"""Backtest B: does a per-second order-book signal keep working under event stress?

Each day in the config has a role:
  train    normal days the model learns from
  control  a held-out normal day (how good is the model on an ordinary day it has not seen?)
  event    event / stress days (same model, unchanged)
The gap between control and event days is the answer. Results are also split by minutes since t0, so
you can see when the signal breaks down and whether it recovers.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm

from . import metrics as M
from .models import GBM, Logit, Prior

TICK = 0.25
NORMAL = ("train", "control")   # every other role (event, post, ...) is compared against these


# ---------------- data ----------------
def available_days(cfg: dict) -> list[dict]:
    """Days whose book-feature file exists; missing ones are reported and skipped (e.g. not built yet)."""
    root = cfg["_data_root"]
    keep = []
    for d in cfg["days"]:
        f = root / cfg["data"]["book_features"].format(symbol=cfg["symbol"], date=d["date"])
        if f.exists():
            keep.append(d)
        else:
            print(f"  skipping {d['date']} ({d['role']}): {f.name} not built")
    return keep


def load_day(cfg: dict, day: dict) -> pd.DataFrame:
    root = cfg["_data_root"]
    f = root / cfg["data"]["book_features"].format(symbol=cfg["symbol"], date=day["date"])
    df = pd.read_parquet(f)
    t0 = pd.Timestamp(day["t0"])
    df = df[df.index >= df.index[0] + pd.Timedelta(seconds=cfg["data"].get("warmup_s", 300))]
    if "from" in day:
        df = df[df.index >= pd.Timestamp(day["from"])]
    if "to" in day:
        df = df[df.index < pd.Timestamp(day["to"])]
    df["tau_min"] = (df.index - t0).total_seconds() / 60.0
    df["date"] = day["date"]
    df["role"] = day["role"]
    return df


# ---------------- features / labels ----------------
FEATURES = ["spread_ticks", "imb1", "imb5", "imb10", "micro_dev", "ofi_1", "ofi_5", "ofi_10",
            "tflow_5", "tflow_30", "ret_1", "ret_5", "ret_30", "rv_60", "cancel_ratio_10",
            "act_10", "logdepth1", "logdepth5"]


def make_features(df: pd.DataFrame) -> pd.DataFrame:
    """Backward-looking only. Scale-free where possible so normal and stress days are comparable."""
    bid, ask = df["bid_px"], df["ask_px"]
    mid = (bid + ask) / 2
    bq, aq = df["bid_q1"], df["ask_q1"]
    X = pd.DataFrame(index=df.index)
    X["spread_ticks"] = (ask - bid) / TICK
    X["imb1"] = (bq - aq) / (bq + aq)
    X["imb5"] = (df["bid_q5"] - df["ask_q5"]) / (df["bid_q5"] + df["ask_q5"])
    X["imb10"] = (df["bid_q10"] - df["ask_q10"]) / (df["bid_q10"] + df["ask_q10"])
    micro = (bid * aq + ask * bq) / (bq + aq)
    X["micro_dev"] = (micro - mid) / TICK
    depth = ((bq + aq) / 2).rolling(60, min_periods=10).mean()
    for w in (1, 5, 10):
        X[f"ofi_{w}"] = df["ofi"].rolling(w, min_periods=1).sum() / depth
    for w in (5, 30):
        v = df["trade_vol"].rolling(w, min_periods=1).sum()
        X[f"tflow_{w}"] = (df["buy_vol"] - df["sell_vol"]).rolling(w, min_periods=1).sum() / (v + 1)
    dm = mid.diff() / TICK
    for w in (1, 5, 30):
        X[f"ret_{w}"] = (mid - mid.shift(w)) / TICK
    X["rv_60"] = dm.rolling(60, min_periods=20).std()
    X["cancel_ratio_10"] = df["cancels"].rolling(10, min_periods=1).sum() / (df["adds"].rolling(10, min_periods=1).sum() + 1)
    X["act_10"] = np.log1p(df["n_events"].rolling(10, min_periods=1).sum())
    X["logdepth1"] = np.log1p(bq + aq)
    X["logdepth5"] = np.log1p(df["bid_q5"] + df["ask_q5"])
    return X


def make_label(df: pd.DataFrame, h: int) -> pd.Series:
    mid = (df["bid_px"] + df["ask_px"]) / 2
    return (mid.shift(-h) - mid) / TICK          # mid move in ticks over the next h seconds


# ---------------- backtest ----------------
VARIANTS = [("prior", "baseline: train up-share", None),
            ("logit", "logistic, imbalance only", ["imb1"]),
            ("logit", "logistic, all book features", FEATURES),
            ("gbm", "LightGBM, all book features", FEATURES)]


def run(cfg: dict, out: Path) -> dict:
    days = [load_day(cfg, d) for d in available_days(cfg)]
    for d in days:
        d[FEATURES] = make_features(d)[FEATURES]
    horizons = cfg["backtest"]["horizons_s"]
    bucket = cfg["backtest"].get("bucket_min", 10)
    rows, curves = [], []
    for h in horizons:
        parts = []
        for d in days:
            d = d.copy()
            d["y"] = make_label(d, h)
            parts.append(d)
        allp = pd.concat(parts)
        ok = allp[FEATURES + ["y"]].replace([np.inf, -np.inf], np.nan).notna().all(axis=1)
        allp = allp[ok]
        tr = allp[(allp.role == "train") & (allp.y != 0)]       # learn only from seconds where the mid moved
        for kind, label, cols in VARIANTS:
            cols_ = cols or FEATURES
            try:
                m = {"prior": Prior, "logit": Logit, "gbm": GBM}[kind]()
            except ImportError:
                continue                                       # lightgbm not installed
            m.fit(tr[cols_].values, (tr.y > 0).astype(int).values)
            for date, g in allp[allp.role != "train"].groupby("date"):
                p = m.predict_proba_up(g[cols_].values)
                y = g.y.values
                r = dict(horizon_s=h, model=label, date=date, role=g.role.iloc[0], n=len(g),
                         n_moves=int((y != 0).sum()), hit_rate=M.hit_rate(y, p), auc=M.auc(y, p))
                pos = np.where(p > 0.52, 1, np.where(p < 0.48, -1, 0))[::h]
                gross = (pos * y[::h]).sum()
                r.update(trades=int(np.abs(pos).sum()), gross_ticks=float(gross),
                         net_ticks=float(gross - np.abs(pos).sum() * cfg["backtest"]["cost_ticks_round_trip"]))
                rows.append(r)
                if kind == "logit" and cols is FEATURES:
                    gb = (g.tau_min // bucket) * bucket
                    for b, idx in pd.Series(np.arange(len(g)), index=gb.values).groupby(level=0):
                        ii = idx.values
                        curves.append(dict(horizon_s=h, date=date, role=g.role.iloc[0], tau_bucket=b,
                                           auc=M.auc(y[ii], p[ii]), hit_rate=M.hit_rate(y[ii], p[ii]),
                                           n_moves=int((y[ii] != 0).sum())))
            # in-sample reference for the main model
            if kind == "logit" and cols is FEATURES:
                pin = m.predict_proba_up(tr[cols_].values)
                rows.append(dict(horizon_s=h, model=label, date="train (in-sample)", role="train",
                                 n=len(tr), n_moves=len(tr), hit_rate=M.hit_rate(tr.y.values, pin),
                                 auc=M.auc(tr.y.values, pin)))
    res, cur = pd.DataFrame(rows), pd.DataFrame(curves)
    res.to_csv(out / "book_backtest_results.csv", index=False)
    cur.to_csv(out / "book_auc_by_tau.csv", index=False)
    _plot_curves(cur, out, cfg)
    liq = liquidity_study(days, cfg, out)
    return {"results": res, "curves": cur, "liquidity": liq}


def _plot_curves(cur: pd.DataFrame, out: Path, cfg: dict):
    hs = sorted(cur.horizon_s.unique())
    fig, axes = plt.subplots(1, len(hs), figsize=(6 * len(hs), 4), squeeze=False)
    for ax, h in zip(axes[0], hs):
        c = cur[cur.horizon_s == h]
        for (date, role), g in c.groupby(["date", "role"]):
            ax.plot(g.tau_bucket, g.auc, marker="o", label=f"{date} ({role})",
                    color="grey" if role == "control" else None, lw=1 if role == "control" else 2)
        ax.axhline(0.5, color="k", lw=0.6); ax.axvline(0, color="k", ls=":", lw=0.8)
        ax.set_title(f"AUC of the book model, horizon {h}s"); ax.set_xlabel("minutes since t0")
        ax.set_ylabel("AUC (0.5 = no information)"); ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(out / "book_auc_by_tau.png", dpi=130); plt.close(fig)


# ---------------- descriptive liquidity study ----------------
def liquidity_study(days: list[pd.DataFrame], cfg: dict, out: Path) -> pd.DataFrame:
    """Per minute since t0: spread, depth, cancels, volume, volatility; per bucket: price impact (lambda)."""
    recs, lam = [], []
    bucket = cfg["backtest"].get("bucket_min", 10)
    for d in days:
        mid = (d["bid_px"] + d["ask_px"]) / 2
        g = pd.DataFrame({
            "spread_ticks": (d["ask_px"] - d["bid_px"]) / TICK,
            "depth_l1": (d["bid_q1"] + d["ask_q1"]) / 2,
            "depth_l5": (d["bid_q5"] + d["ask_q5"]) / 2,
            "cancels_per_s": d["cancels"], "volume_per_s": d["trade_vol"],
            "abs_move_ticks_per_s": (mid.diff().abs() / TICK)}, index=d.index)
        g["minute"] = np.floor(d["tau_min"]).astype(int)
        agg = g.groupby("minute").agg({"spread_ticks": "mean", "depth_l1": "median", "depth_l5": "median",
                                        "cancels_per_s": "mean", "volume_per_s": "mean",
                                        "abs_move_ticks_per_s": "mean"})
        agg["date"], agg["role"] = d["date"].iloc[0], d["role"].iloc[0]
        recs.append(agg.reset_index())
        # price impact: 10-second mid change on 10-second OFI, per bucket
        dm10 = (mid.shift(-10) - mid) / TICK
        ofi10 = d["ofi"][::-1].rolling(10, min_periods=1).sum()[::-1].shift(-1)
        z = pd.DataFrame({"dm": dm10, "ofi": ofi10, "b": (d["tau_min"] // bucket) * bucket}).iloc[::10].dropna()
        for b, zz in z.groupby("b"):
            if len(zz) > 20 and zz.ofi.std() > 0:
                f = sm.OLS(zz.dm, sm.add_constant(zz.ofi / 100)).fit()
                lam.append(dict(date=d["date"].iloc[0], role=d["role"].iloc[0], tau_bucket=b,
                                lambda_ticks_per_100=f.params.iloc[1], r2=f.rsquared, n=len(zz)))
    liq, lam = pd.concat(recs), pd.DataFrame(lam)
    liq.to_csv(out / "liquidity_by_minute.csv", index=False)
    lam.to_csv(out / "price_impact_by_bucket.csv", index=False)

    cols = ["spread_ticks", "depth_l1", "depth_l5", "cancels_per_s", "volume_per_s", "abs_move_ticks_per_s"]
    fig, axes = plt.subplots(2, 4, figsize=(20, 8))
    for ax, c in zip(axes.flat, cols):
        for (date, role), g in liq.groupby(["date", "role"]):
            ev = role not in NORMAL
            ax.plot(g.minute, g[c].rolling(3, min_periods=1).mean(), label=f"{date} ({role})",
                    color=None if ev else "grey", alpha=1 if ev else 0.6, lw=1.6 if ev else 0.9)
        ax.set_title(c); ax.set_xlabel("minutes since t0"); ax.axvline(0, color="k", ls=":", lw=0.8)
    ax = axes.flat[6]
    for (date, role), g in lam.groupby(["date", "role"]):
        ev = role not in NORMAL
        ax.plot(g.tau_bucket, g.lambda_ticks_per_100, marker="o", label=f"{date} ({role})",
                color=None if ev else "grey", lw=1.6 if ev else 0.9)
    ax.set_title("price impact: ticks per 100 contracts of OFI (10s)"); ax.set_xlabel("minutes since t0")
    axes.flat[7].axis("off")
    h, l = axes.flat[0].get_legend_handles_labels()
    axes.flat[7].legend(h, l, loc="center", fontsize=9)
    fig.suptitle(f"{cfg['event']['id']}: liquidity, event days (colour) vs normal days (grey)")
    fig.tight_layout(); fig.savefig(out / "liquidity.png", dpi=120); plt.close(fig)

    summ = liq.groupby("role")[cols].mean()
    summ["lambda_ticks_per_100"] = lam.groupby("role").lambda_ticks_per_100.mean()
    norm = liq[liq.role.isin(NORMAL)][cols].mean()
    norm["lambda_ticks_per_100"] = lam[lam.role.isin(NORMAL)].lambda_ticks_per_100.mean()
    for r in [r for r in summ.index if r not in NORMAL]:
        summ.loc[f"{r} / normal"] = summ.loc[r] / norm
    summ.to_csv(out / "liquidity_summary.csv")
    return summ
