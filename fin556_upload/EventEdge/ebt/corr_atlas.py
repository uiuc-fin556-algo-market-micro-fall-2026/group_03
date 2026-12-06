"""Correlation atlas: how prediction-market probabilities and CME futures move together, event by event.

Descriptive only (no trading rule, no model). Same measures for every event so events can be compared:

  1. Contemporaneous correlation   corr(dp over h minutes, log return over the same h minutes), h = 1, 5, 15, 60,
                                   on NON-overlapping intervals (so N is honest), per regime (pre / event / post).
                                   Also beta = bp move per +10 percentage points, and the share of intervals in
                                   which the probability moved at all (N_active).
  2. Lead-lag                      corr(dp(t), return(t + L)) on 1- and 5-minute bars, L in [-max_lag, max_lag].
                                   L < 0: CME moved first; L > 0: the prediction market moved first.
                                   Kalshi timestamps are server match times (cloud, TCP), so lags below a minute
                                   are not interpreted.
  3. Volatility regime             the same contemporaneous correlation, split by whether ES 60-minute realized
                                   volatility (backward-looking) is above its 80th percentile over the window.
  4. Rolling correlation           corr of 5-minute dp and returns over a rolling 2-hour window (shape over time).
  5. Context                       ES-ZN return correlation per regime (stock-bond co-movement).

Signs are as observed: a positive corr for `pres_R` and ES means "Trump more likely <-> ES up". Outcomes moved
markets in opposite directions in 2024 and 2026, so compare magnitudes across events, not signs.
"""
from __future__ import annotations

import copy
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import yaml

from .data import build_panel, load_config
from .features import instruments, root, signals


def _ts(x):
    t = pd.Timestamp(x)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


def _merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def fisher_ci(r: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if not np.isfinite(r) or n < 4:
        return np.nan, np.nan
    r = float(np.clip(r, -0.999999, 0.999999))
    f, se = np.arctanh(r), 1 / np.sqrt(n - 3)
    return float(np.tanh(f - z * se)), float(np.tanh(f + z * se))


def sample_grid(w: pd.DataFrame, h: int) -> pd.DataFrame:
    """Rows on a clock grid of h minutes (minute-of-day divisible by h), so intervals never overlap."""
    mod = (w.index.hour * 60 + w.index.minute) % h
    return w[mod == 0]


def contemporaneous(w: pd.DataFrame, sig: str, sym: str, h: int) -> dict:
    g = sample_grid(w, h)
    dp = g[f"{sig}_p"].diff()
    r = np.log(g[f"{sym}_close"]).diff()
    gap = g.index.to_series().diff() != pd.Timedelta(minutes=h)    # interval must be exactly h minutes
    d = pd.concat([dp, r], axis=1, keys=["dp", "r"])[~gap.values].dropna()
    n = len(d)
    act = d[d.dp != 0]
    out = dict(n=n, n_active=len(act), share_active=len(act) / n if n else np.nan)
    if n >= 10 and d.dp.std() > 0 and d.r.std() > 0:
        c = d.dp.corr(d.r)
        lo, hi = fisher_ci(c, n)
        beta = np.polyfit(d.dp, 1e4 * d.r, 1)[0] * 0.10          # bp per +10 pp
        out.update(corr=c, ci_lo=lo, ci_hi=hi, beta_bp_per_10pp=beta,
                   corr_active=act.dp.corr(act.r) if len(act) >= 10 else np.nan)
    else:
        out.update(corr=np.nan, ci_lo=np.nan, ci_hi=np.nan, beta_bp_per_10pp=np.nan, corr_active=np.nan)
    return out


def lead_lag_curve(w: pd.DataFrame, sig: str, sym: str, bar: int, max_lag: int) -> pd.DataFrame:
    g = sample_grid(w, bar)
    gap = (g.index.to_series().diff() != pd.Timedelta(minutes=bar)).values
    dp = g[f"{sig}_p"].diff().where(~gap)
    r = np.log(g[f"{sym}_close"]).diff().where(~gap)
    rows = []
    for L in range(-max_lag, max_lag + 1):
        rs = r.shift(-L)
        m = dp.notna() & rs.notna()
        n = int(m.sum())
        c = dp[m].corr(rs[m]) if n >= 20 and dp[m].std() > 0 and rs[m].std() > 0 else np.nan
        rows.append(dict(lag_bars=L, lag_min=L * bar, corr=c, n=n))
    return pd.DataFrame(rows)


def summarize_lead_lag(curve: pd.DataFrame) -> dict:
    c = curve.dropna(subset=["corr"])
    if c.empty:
        return dict(peak_lag_min=np.nan, peak_corr=np.nan, corr_lag0=np.nan, band=np.nan,
                    cme_first_mass=np.nan, pm_first_mass=np.nan)
    i = c["corr"].abs().idxmax()
    n = int(c["n"].median())
    band = 1.96 / np.sqrt(n)
    neg = c[c.lag_bars < 0]["corr"].abs()
    pos = c[c.lag_bars > 0]["corr"].abs()
    # "mass" = sum of |corr| above the noise band on each side; which side carries more = who tends to move first
    return dict(peak_lag_min=float(c.loc[i, "lag_min"]), peak_corr=float(c.loc[i, "corr"]),
                corr_lag0=float(c.loc[c.lag_bars == 0, "corr"].iloc[0]) if (c.lag_bars == 0).any() else np.nan,
                band=band, cme_first_mass=float((neg - band).clip(lower=0).sum()),
                pm_first_mass=float((pos - band).clip(lower=0).sum()))


def vol_regime(panel: pd.DataFrame, es: str, window: int, q: float) -> pd.Series:
    r = np.log(panel[f"{es}_close"]).diff()
    rv = r.rolling(window, min_periods=window // 2).std()      # uses rows <= t only
    thr = rv.quantile(q)
    return pd.Series(np.where(rv.isna(), "na", np.where(rv > thr, "high_vol", "low_vol")), index=panel.index)


def event_config(ev: dict, cfg: dict, here: Path, data_root=None, p_method: str | None = None) -> dict:
    """An atlas event is either `config:` (an existing event config, plus `override:`) or `spec:` (inline)."""
    root_dir = Path(data_root).resolve() if data_root else cfg["_data_root"]
    if "config" in ev:
        base = load_config(here / ev["config"], root_dir)
    else:
        base = {"_data_root": root_dir, "_config_path": cfg["_config_path"]}
    ecfg = _merge(base, ev.get("spec", {}))
    ecfg = _merge(ecfg, ev.get("override", {}))
    ecfg["_data_root"] = base["_data_root"]
    if p_method:
        ecfg["data"]["p_method"] = p_method
    ecfg["data"]["stop_after_last_trade"] = True
    return ecfg


def bh_qvalues(p: pd.Series) -> pd.Series:
    """Benjamini-Hochberg q-values (false discovery rate) for a set of p-values; NaN stays NaN."""
    m = p.notna()
    q = pd.Series(np.nan, index=p.index)
    if m.sum() == 0:
        return q
    pv = p[m].sort_values()
    n = len(pv)
    adj = (pv * n / np.arange(1, n + 1)).iloc[::-1].cummin().iloc[::-1].clip(upper=1)
    q[adj.index] = adj
    return q


def run_corr_atlas(cfg: dict, out: Path, data_root=None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    here = Path(cfg["_config_path"]).parent.parent
    H = cfg.get("horizons_min", [1, 5, 15, 60])
    ll_bars = cfg.get("lead_lag", {}).get("bar_min", [1, 5])
    max_lag = cfg.get("lead_lag", {}).get("max_lag_min", 30)
    if not isinstance(max_lag, dict):
        max_lag = {b: max_lag for b in ll_bars}
    roll = cfg.get("rolling", {"bar_min": 15, "window_bars": 16, "plot_days": 2})
    vr = cfg.get("vol_regime", {"window_min": 60, "quantile": 0.8})
    pmeth = cfg.get("p_methods", ["last"])

    atlas, lls, ll_sum, volrows, ctx, rolls, panels, sens = [], [], [], [], [], {}, {}, []
    for ev in cfg["events"]:
        ecfg = event_config(ev, cfg, here, data_root, pmeth[0])
        eid = ecfg["event"]["id"]
        panel = build_panel(ecfg)
        panels[eid] = panel
        sigs, inst = signals(panel), instruments(panel)
        main = ecfg.get("main_signal", sigs[0])
        es = next(s for s in inst if s.startswith("ES"))      # every event carries ES (vol regime, context)
        zn = next((s for s in inst if s.startswith("ZN")), None)
        print(f"[{eid}] panel {panel.shape} {panel.index[0]} -> {panel.index[-1]}")

        for reg, (a, b) in ev["regimes"].items():
            w = panel.loc[_ts(a):_ts(b) - pd.Timedelta(minutes=1)]
            for sig in sigs:
                for sym in inst:
                    for h in H:
                        atlas.append(dict(event=eid, regime=reg, signal=sig, main=sig == main, instrument=root(sym),
                                          h_min=h, **contemporaneous(w, sig, sym, h)))
                    for bar in ll_bars:
                        cur = lead_lag_curve(w, sig, sym, bar, max(1, max_lag[bar] // bar))
                        cur = cur.assign(event=eid, regime=reg, signal=sig, instrument=root(sym), bar_min=bar)
                        lls.append(cur)
                        ll_sum.append(dict(event=eid, regime=reg, signal=sig, main=sig == main,
                                           instrument=root(sym), bar_min=bar, **summarize_lead_lag(cur)))
            if zn:
                for h in H:
                    g = sample_grid(w, h)
                    gap = (g.index.to_series().diff() != pd.Timedelta(minutes=h)).values
                    re, rz = np.log(g[f"{es}_close"]).diff().where(~gap), np.log(g[f"{zn}_close"]).diff().where(~gap)
                    m = re.notna() & rz.notna()
                    ctx.append(dict(event=eid, regime=reg, h_min=h, n=int(m.sum()),
                                    corr_es_zn=re[m].corr(rz[m]) if m.sum() > 10 else np.nan))

        # volatility regime: within the event's analysis span, all signals x instruments, h = 5 and 15
        span = panel.loc[_ts(min(a for a, _ in ev["regimes"].values())):_ts(max(b for _, b in ev["regimes"].values()))]
        lab = vol_regime(span, es, vr["window_min"], vr["quantile"])
        for state in ("low_vol", "high_vol"):
            w = span[lab == state]
            # keep the regular grid inside each state: intervals that cross a state change are dropped by the gap test
            w = w.reindex(pd.date_range(span.index[0], span.index[-1], freq="1min"))
            w = w.where(pd.Series(lab.reindex(w.index).values == state, index=w.index), np.nan)
            for sig in sigs:
                for sym in inst:
                    for h in (5, 15):
                        volrows.append(dict(event=eid, vol_state=state, signal=sig, main=sig == main,
                                            instrument=root(sym), h_min=h, **contemporaneous(w, sig, sym, h)))

        # rolling correlation, main signal vs every instrument
        g = sample_grid(span, roll["bar_min"])
        gap = (g.index.to_series().diff() != pd.Timedelta(minutes=roll["bar_min"])).values
        dp = g[f"{main}_p"].diff().where(~gap)
        rc = {}
        for sym in inst:
            r = np.log(g[f"{sym}_close"]).diff().where(~gap)
            rc[root(sym)] = dp.rolling(roll["window_bars"], min_periods=roll["window_bars"] // 2).corr(r)
        rolls[eid] = (pd.DataFrame(rc), dp, ev["regimes"], main, _ts(ecfg["event"]["t0"]))

        # sensitivity of the main-signal correlations to how the per-minute probability is formed
        for pm in pmeth[1:]:
            p2 = build_panel(event_config(ev, cfg, here, data_root, pm))
            for reg, (a, b) in ev["regimes"].items():
                w = p2.loc[_ts(a):_ts(b) - pd.Timedelta(minutes=1)]
                for sym in inst:
                    for h in H:
                        sens.append(dict(event=eid, regime=reg, p_method=pm, instrument=root(sym), h_min=h,
                                         **contemporaneous(w, main, sym, h)))

    A = pd.DataFrame(atlas)
    # p-value of each correlation (Fisher z) and Benjamini-Hochberg q-value within each event: with hundreds of
    # cells per event, some |corr| beat a single 95% band by chance
    z = np.arctanh(A["corr"].clip(-0.999999, 0.999999)) * np.sqrt((A["n"] - 3).clip(lower=1))
    from scipy.stats import norm
    A["p_value"] = 2 * norm.sf(np.abs(z))
    A["q_value"] = A.groupby("event", group_keys=False)["p_value"].apply(bh_qvalues)
    S = pd.DataFrame(sens)
    if not S.empty:
        base_ = A[A.main][["event", "regime", "instrument", "h_min", "corr"]].assign(p_method=pmeth[0])
        S = pd.concat([base_, S[["event", "regime", "instrument", "h_min", "corr", "p_method"]]])
        S.to_csv(out / "sensitivity_p_method.csv", index=False)
    LL = pd.concat(lls, ignore_index=True)
    LS = pd.DataFrame(ll_sum)
    V = pd.DataFrame(volrows)
    C = pd.DataFrame(ctx)
    A.to_csv(out / "atlas_contemporaneous.csv", index=False)
    LL.to_csv(out / "lead_lag_curves.csv", index=False)
    LS.to_csv(out / "lead_lag_summary.csv", index=False)
    V.to_csv(out / "atlas_vol_regime.csv", index=False)
    C.to_csv(out / "context_es_zn.csv", index=False)
    for eid, (rc, *_rest) in rolls.items():
        rc.to_csv(out / f"rolling_corr_{eid}.csv")

    _plots(A, LL, rolls, cfg, out)
    _summary(A, LS, V, C, cfg, out, S)
    return dict(atlas=A, lead_lag=LS, vol=V, context=C)


# ---------------------------------------------------------------- outputs

def _plots(A, LL, rolls, cfg, out):
    for eid in A.event.unique():
        a = A[(A.event == eid) & A.main]
        piv = a.pivot_table(index="instrument", columns=["regime", "h_min"], values="corr")
        regs = list(dict.fromkeys(a.regime))
        piv = piv.reindex(columns=[(r, h) for r in regs for h in sorted(a.h_min.unique())])
        fig, ax = plt.subplots(figsize=(1.0 + 0.62 * piv.shape[1], 0.5 + 0.45 * piv.shape[0]))
        v = np.nanmax(np.abs(piv.values)) or 0.1
        im = ax.imshow(piv.values, cmap="RdBu_r", vmin=-v, vmax=v, aspect="auto")
        ax.set_xticks(range(piv.shape[1]), [f"{r}\n{h}m" for r, h in piv.columns], fontsize=7)
        ax.set_yticks(range(piv.shape[0]), piv.index, fontsize=8)
        for i in range(piv.shape[0]):
            for j in range(piv.shape[1]):
                if np.isfinite(piv.values[i, j]):
                    ax.text(j, i, f"{piv.values[i, j]:.2f}", ha="center", va="center", fontsize=6.5)
        main = a.signal.iloc[0]
        ax.set_title(f"{eid}: corr(d {main}, return), same interval", fontsize=9)
        fig.colorbar(im, ax=ax, shrink=0.8); fig.tight_layout()
        fig.savefig(out / f"heatmap_{eid}.png", dpi=140); plt.close(fig)

        # lead-lag curves, main signal, 1-minute bars, ES and ZN, one line per regime
        bar = max(LL.bar_min.unique())
        sub = LL[(LL.event == eid) & (LL.signal == main) & (LL.bar_min == bar) & LL.instrument.isin(["ES", "ZN"])]
        fig, axes = plt.subplots(1, 2, figsize=(11, 3.6), sharey=True)
        for ax, ins in zip(axes, ["ES", "ZN"]):
            for reg in regs:
                c = sub[(sub.instrument == ins) & (sub.regime == reg)]
                if c["corr"].notna().any():
                    ax.plot(c.lag_min, c["corr"], marker=".", ms=3, lw=1, label=reg)
                    n = c["n"].median()
                    ax.axhspan(-1.96 / np.sqrt(n), 1.96 / np.sqrt(n), color="grey", alpha=0.08)
            ax.axvline(0, color="k", lw=0.6); ax.axhline(0, color="k", lw=0.6)
            ax.set_title(f"{ins}", fontsize=9); ax.set_xlabel("lag (min); < 0: CME first, > 0: Kalshi first")
        axes[0].set_ylabel(f"corr(d {main}(t), return(t+L))"); axes[0].legend(fontsize=8)
        fig.suptitle(f"{eid}: lead-lag, {bar}-minute changes (grey = 95% noise band)", fontsize=9)
        fig.tight_layout(); fig.savefig(out / f"lead_lag_{eid}.png", dpi=140); plt.close(fig)

    # correlation vs horizon: the "zoom out" profile, main signal, per regime
    for eid in A.event.unique():
        a = A[(A.event == eid) & A.main]
        ins_list = [i for i in ("ES", "NQ", "ZN", "ZB") if i in set(a.instrument)]
        fig, axes = plt.subplots(1, len(ins_list), figsize=(3.2 * len(ins_list), 3.3), sharey=True)
        for ax, ins in zip(np.atleast_1d(axes), ins_list):
            for k, reg in enumerate(dict.fromkeys(a.regime)):
                c = a[(a.instrument == ins) & (a.regime == reg)].sort_values("h_min")
                c = c[c["corr"].notna()]
                ax.plot(c.h_min, c["corr"], marker="o", ms=3, lw=1.2, color=f"C{k}", label=reg)
                ax.fill_between(c.h_min, c.ci_lo, c.ci_hi, color=f"C{k}", alpha=0.12)
            ax.set_xscale("log"); ax.axhline(0, color="k", lw=0.6)
            hs = sorted(a.h_min.unique()); ax.set_xticks(hs, [str(h) for h in hs])
            ax.set_title(ins, fontsize=9); ax.set_xlabel("interval h (min)")
        np.atleast_1d(axes)[0].set_ylabel(f"corr(d {a.signal.iloc[0]}, return)")
        np.atleast_1d(axes)[0].legend(fontsize=8)
        fig.suptitle(f"{eid}: correlation by interval length (band = 95% CI)", fontsize=9)
        fig.tight_layout(); fig.savefig(out / f"horizon_profile_{eid}.png", dpi=140); plt.close(fig)

    for eid, (rc, dp, regs, main, t0) in rolls.items():
        d = cfg.get("rolling", {}).get("plot_days", 2)
        sub = rc.loc[t0 - pd.Timedelta(days=d): t0 + pd.Timedelta(days=d)]
        fig, ax = plt.subplots(figsize=(12, 3.6))
        for ins in [c for c in ("ES", "NQ", "RTY", "ZN") if c in sub]:
            ax.plot(sub.index, sub[ins], lw=1.0, label=ins)
        if "event" in regs:
            ax.axvspan(_ts(regs["event"][0]), _ts(regs["event"][1]), color="C7", alpha=0.12)
            ax.text(_ts(regs["event"][0]), 0.95, "event", fontsize=7, va="top")
        rb = cfg.get("rolling", {})
        band = 1.96 / np.sqrt(rb.get("window_bars", 16))
        ax.axhspan(-band, band, color="grey", alpha=0.1)
        ax.axhline(0, color="k", lw=0.6); ax.set_ylim(-1, 1)
        ax.set_ylabel(f"rolling corr(d {main}, return)"); ax.legend(fontsize=8, ncol=4)
        ax.set_title(f"{eid}: {rb.get('bar_min', 15)}-minute changes, rolling "
                     f"{rb.get('bar_min', 15) * rb.get('window_bars', 16) / 60:.0f}-hour correlation, "
                     f"t0 +/- {d} days (grey = 95% noise band)", fontsize=9)
        fig.tight_layout(); fig.savefig(out / f"rolling_corr_{eid}.png", dpi=140); plt.close(fig)


def cross_event_table(A: pd.DataFrame, LS: pd.DataFrame) -> pd.DataFrame:
    """One row per event: how strong the main-signal link is on the event, and at what interval it appears."""
    rows = []
    for eid in dict.fromkeys(A.event):
        a = A[(A.event == eid) & A.main & (A.regime == "event")]
        if a.empty:
            continue
        r = dict(event=eid, main_signal=a.signal.iloc[0])
        for ins in ("ES", "ZN"):
            x = a[a.instrument == ins].set_index("h_min")
            for h in (5, 15, 60):
                r[f"{ins} {h}m"] = x["corr"].get(h, np.nan)
            sig = x[(x.q_value < 0.05)].index
            r[f"{ins}: first h with q<0.05"] = int(min(sig)) if len(sig) else np.nan
        l = LS[(LS.event == eid) & LS.main & (LS.regime == "event") & (LS.instrument == "ES") & (LS.bar_min == 5)]
        if not l.empty:
            r["ES lead-lag peak (min, 5m bars)"] = l.peak_lag_min.iloc[0]
            r["ES peak corr"] = l.peak_corr.iloc[0]
        r["event hours"] = round(a[(a.instrument == "ES") & (a.h_min == min(a.h_min))]["n"].iloc[0]
                                 * min(a.h_min) / 60, 1)
        rows.append(r)
    return pd.DataFrame(rows)


def _summary(A, LS, V, C, cfg, out, S=None):
    L = ["# Correlation atlas", "",
         "Descriptive: how prediction-market probabilities and CME futures move together. No model, no trading rule.",
         "corr = correlation of the probability change and the futures log return over the SAME non-overlapping "
         "h-minute interval. beta = bp futures move per +10 percentage points. Signs as observed (a positive corr "
         "means the outcome becoming more likely went with the futures going up). 95% CI from Fisher z. "
         "* = Benjamini-Hochberg q < 0.05 within the event (corrects for the many cells tested).", ""]
    X = cross_event_table(A, LS)
    if not X.empty:
        L += ["## Across events (event regime, main signal)", "",
              "Correlation of the main signal with ES / ZN over 5, 15, 60 minutes; the shortest interval whose "
              "correlation survives the false-discovery correction; the ES lead-lag peak on 5-minute changes "
              "(< 0: CME first).", "", X.round(2).to_markdown(index=False), ""]
        X.to_csv(out / "cross_event.csv", index=False)
    for eid in A.event.unique():
        a = A[(A.event == eid) & A.main].copy()
        main = a.signal.iloc[0]
        a["corr [95% CI]"] = a.apply(lambda x: f"{x['corr']:+.2f} [{x.ci_lo:+.2f}, {x.ci_hi:+.2f}]"
                                     + ("*" if x.q_value < 0.05 else "")
                                     if np.isfinite(x["corr"]) else "", axis=1)
        piv = a.pivot_table(index=["regime", "h_min"], columns="instrument", values="corr [95% CI]", aggfunc="first")
        piv = piv.reindex(list(dict.fromkeys(zip(a.regime, a.h_min))))
        nn = a[a.instrument == "ES"].set_index(["regime", "h_min"])[["n", "share_active"]]
        piv = piv.join(nn.rename(columns={"n": "N", "share_active": "share with dp != 0"}).round(2))
        L += [f"## {eid}: main signal `{main}`", "", piv.reset_index().to_markdown(index=False), ""]
        b = a.pivot_table(index=["regime", "h_min"], columns="instrument", values="beta_bp_per_10pp").round(1)
        b = b.reindex(list(dict.fromkeys(zip(a.regime, a.h_min))))
        L += [f"beta, bp per +10 pp of `{main}`:", "", b.reset_index().to_markdown(index=False), ""]
        # all signals, h = 15, event regime
        ev = A[(A.event == eid) & (A.h_min == 15)]
        allsig = ev.pivot_table(index=["regime", "signal"], columns="instrument", values="corr").round(2)
        L += [f"All signals, h = 15 min (corr):", "", allsig.reset_index().to_markdown(index=False), ""]

    L += ["## Lead-lag (main signal)", "",
          "Peak = lag with the largest |corr|. L < 0: CME moved first. `band` = 95% noise level. "
          "`CME-first mass` / `Kalshi-first mass` = sum of |corr| above the band at negative / positive lags. "
          "Kalshi timestamps are server match times, so only minute-scale lags are read.", ""]
    ls = LS[LS.main].copy()
    ls = ls[["event", "regime", "instrument", "bar_min", "peak_lag_min", "peak_corr", "corr_lag0", "band",
             "cme_first_mass", "pm_first_mass"]].round(3)
    L += [ls.to_markdown(index=False), ""]

    L += ["## Volatility regime (main signal, ES 60-min realized vol above / below its 80th percentile)", ""]
    v = V[V.main].pivot_table(index=["event", "h_min", "vol_state"], columns="instrument", values="corr").round(2)
    vn = V[V.main & (V.instrument == "ES")].set_index(["event", "h_min", "vol_state"])["n"]
    L += [v.join(vn.rename("N")).reset_index().to_markdown(index=False), ""]

    if S is not None and not S.empty:
        sv = S[(S.regime == "event") & S.instrument.isin(["ES", "ZN"])].pivot_table(
            index=["event", "instrument", "h_min"], columns="p_method", values="corr").round(2)
        L += ["## Sensitivity: per-minute probability = last trade vs volume-weighted average (event regime)", "",
              sv.reset_index().to_markdown(index=False), ""]
    L += ["## Context: ES-ZN return correlation by regime", "",
          C.pivot_table(index=["event", "regime"], columns="h_min", values="corr_es_zn").round(2).reset_index()
          .to_markdown(index=False), "",
          "Plots: `heatmap_<event>.png`, `horizon_profile_<event>.png`, `lead_lag_<event>.png`, `rolling_corr_<event>.png`. "
          "Every number: `atlas_contemporaneous.csv`, `lead_lag_summary.csv`, `lead_lag_curves.csv`, "
          "`atlas_vol_regime.csv`.", ""]
    (out / "summary.md").write_text("\n".join(L))
