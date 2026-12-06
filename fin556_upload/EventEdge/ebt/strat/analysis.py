"""Volatility warning, reaction paths and scenario pricing (the descriptive / forecasting building blocks)."""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm

from ..features import generic_cme_columns, make_features, make_label, root
from ..metrics import auc
from ..models import Logit


# ---------------- volatility warning ----------------
def vol_dataset(panel, cfg, target, h=5):
    X = make_features(panel, target, cfg["backtest"]["lags_min"], ("cme", "time"), cfg)
    cols = generic_cme_columns(X) + ["tau_min", "min_since_marker", "markers_passed"]
    y = make_label(panel, target, h)
    ratio = y.abs() / (X["rv_tgt_60"] * np.sqrt(h) + 1e-12)
    return X[cols], ratio


def train_vol_warning(train_parts, h=5):
    """train_parts: list of (X, ratio). Label = ratio above its pooled median. Returns (model, cols, threshold)."""
    X = pd.concat([p[0] for p in train_parts])
    r = pd.concat([p[1] for p in train_parts])
    ok = r.notna() & X.notna().all(axis=1)
    thr = float(np.median(r[ok]))
    m = Logit(C=0.1).fit(X[ok].values, (r[ok] > thr).astype(int).values)
    return m, list(X.columns), thr


def predict_vol(model, X):
    p = pd.Series(np.nan, index=X.index)
    ok = X.notna().all(axis=1)
    p[ok] = model.predict_proba_up(X[ok].values)
    return p


def plot_vol_warning(pred, ratio, thr, windows, markers, path, title):
    fig, ax = plt.subplots(2, 1, figsize=(14, 6), sharex=True)
    ax[0].plot(pred.index, pred.rolling(5, min_periods=1).mean(), lw=0.8, color="tab:red")
    ax[0].set_ylabel("P(big move, next 5 min)")
    ax[1].plot(ratio.index, ratio.rolling(5, min_periods=1).mean(), lw=0.8)
    ax[1].axhline(thr, color="k", ls=":", lw=0.8)
    ax[1].set_ylabel("|5-min move| / recent vol")
    for name, (a, b) in windows.items():
        for x in ax:
            x.axvspan(pd.Timestamp(a), pd.Timestamp(b), alpha=0.07, label=name)
    for t in markers:
        for x in ax:
            x.axvline(pd.Timestamp(t), color="grey", lw=0.5, ls=":")
    ax[0].legend(fontsize=7, loc="upper left")
    fig.suptitle(title); fig.tight_layout(); fig.savefig(path, dpi=120); plt.close(fig)


# ---------------- reaction paths ----------------
def reaction_paths(panel, news, k=3, pre=10, post=60):
    """Average cumulative log return (bp) around news, signed by the direction of the first k minutes.

    A path that keeps rising after minute k = continuation; one that falls back = reversal.
    """
    rows = []
    insts = [c[:-6] for c in panel if c.endswith("_close")]
    for s in insts:
        lc = np.log(panel[f"{s}_close"])
        for t in news:
            if t not in panel.index:
                continue
            m = panel.index.get_loc(t)
            if m - pre < 1 or m + post >= len(panel):
                continue
            base = lc.iloc[m - 1]
            seg = (lc.iloc[m - pre: m + post + 1] - base).values * 1e4
            first = lc.iloc[m + k - 1] - base
            if np.isnan(first) or first == 0 or np.isnan(seg).any():
                continue
            rows.append(pd.Series(seg * np.sign(first), index=np.arange(-pre, post + 1), name=(root(s), t)))
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows)


def plot_paths(paths_by_event: dict, path, k=3):
    evs = list(paths_by_event)
    fig, axes = plt.subplots(1, len(evs), figsize=(7 * len(evs), 4.5), squeeze=False)
    for ax, ev in zip(axes[0], evs):
        P = paths_by_event[ev]
        if P.empty:
            continue
        for r_, g in P.groupby(level=0):
            ax.plot(g.columns, g.mean(), label=f"{r_} (n={len(g)})", lw=1.4)
        ax.axvline(0, color="k", lw=0.6); ax.axvline(k, color="k", ls=":", lw=0.6); ax.axhline(0, color="k", lw=0.6)
        ax.set_title(f"{ev}: average path after news, signed by first {k}-min move")
        ax.set_xlabel("minutes since news"); ax.set_ylabel("bp, + = direction of the first move")
        ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def path_summary(P: pd.DataFrame, k=3, horizons=(5, 15, 30, 60)):
    """Signed move at minute k and the extra move after it: >0 continuation, <0 reversal."""
    if P.empty:
        return pd.DataFrame()
    out = []
    for r_, g in P.groupby(level=0):
        row = {"instrument": r_, "n_news": len(g), f"move_first_{k}m_bp": g[k].mean()}
        for h in horizons:
            if h in g.columns:
                extra = g[h] - g[k]
                row[f"extra_{k}->{h}m_bp"] = extra.mean()
                row[f"share_continue_{h}m"] = (extra > 0).mean()
        out.append(row)
    return pd.DataFrame(out)


# ---------------- scenario pricing ----------------
def scenario_table(panel, signal, window, step=5, checkpoints=None):
    """Value of the outcome per instrument and how much of it is still unpriced at each checkpoint.

    beta: bp move per unit change in P(outcome), from step-minute changes over the window (HAC t-stat).
    At a checkpoint with probability p: priced so far (since window start) = beta*(p - p0);
    remaining if the outcome happens = beta*(1-p); if it does not = -beta*p.
    """
    a, b = (pd.Timestamp(x) for x in window)
    w = panel.loc[a:b]
    pw = w[f"{signal}_p"]
    rows, betas = [], {}
    for s in [c[:-6] for c in w if c.endswith("_close")]:
        d = pd.concat([1e4 * np.log(w[f"{s}_close"]).iloc[::step].diff(), pw.iloc[::step].diff()],
                      axis=1, keys=["r", "dp"]).dropna()
        if len(d) < 10 or d.dp.std() == 0:
            continue
        f = sm.OLS(d.r, sm.add_constant(d.dp)).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
        betas[root(s)] = (f.params["dp"], f.tvalues["dp"])
    p0 = pw.dropna().iloc[0]
    cps = checkpoints or list(pd.date_range(a, b, freq="1h"))
    for t in cps:
        if t not in pw.index or np.isnan(pw.loc[t]):
            continue
        p = pw.loc[t]
        for r_, (bt, tt) in betas.items():
            s = next(c[:-6] for c in w if c.endswith("_close") and root(c[:-6]) == r_)
            later = {}
            for H in (60, 240):
                t2 = t + pd.Timedelta(minutes=H)
                later[f"realised_next_{H}m_bp"] = 1e4 * np.log(w[f"{s}_close"].asof(t2) / w[f"{s}_close"].asof(t)) \
                    if t2 <= w.index[-1] else np.nan
            rows.append(dict(time=t, instrument=r_, p=p, beta_bp=bt, beta_t=tt, priced_so_far_bp=bt * (p - p0),
                             remaining_if_yes_bp=bt * (1 - p), remaining_if_no_bp=-bt * p, **later))
    return pd.DataFrame(rows)
