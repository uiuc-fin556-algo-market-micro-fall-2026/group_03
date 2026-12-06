"""Descriptive event study: timeline, lead-lag, and the Snowberg-Wolfers-Zitzewitz style pricing regression."""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm

from .features import instruments, signals


def _ts(x):
    return pd.Timestamp(x).tz_convert("UTC")


def timeline_plot(panel: pd.DataFrame, cfg: dict, path, window=None):
    a, b = (map(_ts, window) if window else (panel.index[0], panel.index[-1]))
    w = panel.loc[a:b]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
    for g in signals(w):
        ax1.plot(w.index, w[f"{g}_p"], label=g, lw=1.2)
    ax1.set_ylabel("Kalshi probability"); ax1.set_ylim(-0.02, 1.02); ax1.legend(loc="upper left", fontsize=8)
    for s in instruments(w):
        c = w[f"{s}_close"]
        first = c.dropna().iloc[0] if c.notna().any() else np.nan
        ax2.plot(w.index, 1e4 * np.log(c / first), label=s, lw=1)
    ax2.set_ylabel("CME move since window start (bp)"); ax2.legend(loc="upper left", fontsize=8, ncol=3)
    for name, t in cfg["event"].get("markers", {}).items():
        t = _ts(t)
        if a <= t <= b:
            for ax in (ax1, ax2):
                ax.axvline(t, color="grey", ls=":", lw=0.8)
            ax1.text(t, 1.0, name, rotation=90, fontsize=6, va="top", ha="right", color="grey")
    ax2.set_xlabel("UTC")
    fig.suptitle(f"{cfg['event']['id']}: prediction market vs CME")
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def lead_lag(panel: pd.DataFrame, signal: str, window, max_lag: int = 15) -> pd.DataFrame:
    """corr(dp_signal(t), ret_sym(t + L)). Peak at L > 0 means the prediction market moves first."""
    a, b = map(_ts, window)
    w = panel.loc[a:b]
    dp = w[f"{signal}_p"].diff()
    out = {}
    for s in instruments(w):
        r = np.log(w[f"{s}_close"]).diff()
        out[s] = {L: dp.corr(r.shift(-L)) for L in range(-max_lag, max_lag + 1)}
    return pd.DataFrame(out).rename_axis("lag_min")


def lead_lag_plot(ll: pd.DataFrame, signal: str, path):
    fig, ax = plt.subplots(figsize=(9, 4))
    for s in ll:
        ax.plot(ll.index, ll[s], marker=".", label=s)
    ax.axvline(0, color="k", lw=0.6); ax.axhline(0, color="k", lw=0.6)
    ax.set_xlabel("lag L in minutes (L > 0: Kalshi leads CME)")
    ax.set_ylabel(f"corr(d {signal}, CME return at t+L)")
    ax.legend(fontsize=8, ncol=3); fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def pricing_regression(panel: pd.DataFrame, signal: str, window, step: int = 5) -> pd.DataFrame:
    """Return over non-overlapping `step`-minute windows on the probability change in the same window.

    beta = log-return (in bp) for a move in the probability from 0 to 1, i.e. the market's valuation of the
    outcome. HAC (Newey-West) standard errors.
    """
    a, b = map(_ts, window)
    w = panel.loc[a:b].iloc[::step]
    dp = w[f"{signal}_p"].diff()
    rows = []
    for s in instruments(w):
        r = 1e4 * np.log(w[f"{s}_close"]).diff()
        d = pd.concat([r, dp], axis=1, keys=["r", "dp"]).dropna()
        if len(d) < 10:
            continue
        fit = sm.OLS(d["r"], sm.add_constant(d["dp"])).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
        rows.append(dict(instrument=s, signal=signal, step_min=step, n=len(d),
                         beta_bp_per_unit_prob=fit.params["dp"], t_stat=fit.tvalues["dp"],
                         p_value=fit.pvalues["dp"], r2=fit.rsquared))
    return pd.DataFrame(rows)
