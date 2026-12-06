"""Walk-forward and cross-event backtests (Backtest A, v2).

1. Walk-forward, direction (within one event)
   Start with everything before the first test hour (the pre-event days + the first hour of the night) as
   training data. Every `step_min` minutes: refit every model on all rows whose labels are already known,
   then predict the next `step_min` minutes. Repeat to the end of the night. All predictions are
   out-of-sample, and the training set grows as the night goes on (expanding window).

2. Walk-forward, magnitude (within one event)
   Same loop, but the label is "big move": |return over h| larger than h-scaled recent volatility times the
   training median of that ratio. Direction depends on which side won; size of the move should not.

3. Cross-event, magnitude
   Train on one whole event (e.g. 2024), test on the election night of another (e.g. 2026) with sign-free
   features only. This is the "learn from past events, predict the next one" test.

Every model sees the same rows; feature sets differ only by the named groups in ebt/features.py.
Uncertainty: 95% block-bootstrap interval (30-minute blocks) for the AUC gain from adding Kalshi.
"""
from __future__ import annotations

import time

import numpy as np
import pandas as pd

from . import metrics as M
from .features import generic_cme_columns, make_features, make_label, root
from .models import MODEL_NAMES, make_model


def _ts(x):
    t = pd.Timestamp(x)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


BASE_SET = "CME + time"
KALSHI_SET = "CME + time + Kalshi"


def feature_sets(panel, cfg, target, lags):
    """name -> DataFrame. 'AR' = own past returns only. Kalshi set includes the S&P-implied block when present."""
    full = make_features(panel, target, lags, ("cme", "time", "pm_dp", "pm_act", "sp"), cfg)
    cme_time = [c for c in make_features(panel, target, lags, ("cme", "time"), cfg)]
    dp = [c for c in full if c.startswith(("dp_", "surprise_", "level_", "unc_"))]
    act = [c for c in full if c.startswith(("pmn_", "pmvol_", "pmflow_"))]
    sp = [c for c in full if c.startswith(("dsp_", "sp_gap"))]
    own = [c for c in full if c.startswith(f"ret_{root(target)}_")]
    return full, {
        "AR (own past returns)": own,
        BASE_SET: cme_time,
        KALSHI_SET: cme_time + dp + act + sp,
        "CME + time + Kalshi prob moves": cme_time + dp,
        "CME + time + Kalshi activity": cme_time + act,
    }


def grid(models):
    """(model, feature set) pairs to run: every model on base vs Kalshi; ablations and AR on fast models."""
    g = [("prior", BASE_SET), ("logit", "AR (own past returns)")]
    for m in models:
        if m == "prior":
            continue
        g += [(m, BASE_SET), (m, KALSHI_SET)]
    for m in ("logit", "lgbm"):
        if m in models:
            g += [(m, "CME + time + Kalshi prob moves"), (m, "CME + time + Kalshi activity")]
    return g


def _big_move_label(y, rv60, h):
    """|fwd return| relative to recent volatility scaled to the horizon."""
    return y.abs() / (rv60 * np.sqrt(h) + 1e-12)


def walk_forward(panel, cfg, target, h, models, kind="direction", seed=0):
    wf = cfg["backtest"]["walkforward"]
    lags = cfg["backtest"]["lags_min"]
    night0, night1 = map(_ts, wf["night"])
    first, step = night0 + pd.Timedelta(minutes=wf["first_test_after_min"]), pd.Timedelta(minutes=wf["step_min"])
    full, sets = feature_sets(panel, cfg, target, lags)
    y = make_label(panel, target, h)
    core = full[[c for c in full if c.startswith(f"ret_{root(target)}_")]].notna().all(axis=1)
    ok = (y.notna() & core).values
    idx = panel.index
    rv = full["rv_tgt_60"]
    ratio = _big_move_label(y, rv, h)
    preds = {k: [] for k in grid(models)}
    truth, times, rets = [], [], []
    r = first
    while r < night1:
        tr = ok & (idx + pd.Timedelta(minutes=h) <= r) & (idx >= _ts(cfg["window"]["start"]))
        te = ok & (idx >= r) & (idx < min(r + step, night1))
        if te.sum() and tr.sum() > 200:
            if kind == "direction":
                ytr = (y[tr] > 0).astype(int).values
                yte = y[te].values
            else:
                thr = np.nanmedian(ratio[tr].values)
                ytr = (ratio[tr] > thr).astype(int).values
                yte = np.where(ratio[te].values > thr, 1.0, -1.0)   # +1 big, -1 small (same API as returns)
            for (mname, fset) in preds:
                m = make_model(mname, seed)
                if m is None:
                    continue
                cols = sets[fset]
                m.fit(full.loc[tr, cols].values, ytr)
                preds[(mname, fset)].append(m.predict_proba_up(full.loc[te, cols].values))
            truth.append(yte); times.append(idx[te]); rets.append(y[te].values)
        r += step
    if not truth:
        return None
    out = {"truth": np.concatenate(truth), "times": np.concatenate(times), "ret": np.concatenate(rets),
           "pred": {k: np.concatenate(v) for k, v in preds.items() if v}}
    return out


def block_bootstrap_delta(truth, p_a, p_b, times, block_min=30, reps=500, seed=0):
    """AUC(p_b) - AUC(p_a) with a 95% interval from resampling 30-minute blocks."""
    m = truth != 0
    truth, p_a, p_b, times = truth[m], p_a[m], p_b[m], pd.DatetimeIndex(times[m])
    blocks = ((times - times[0]).total_seconds() // (60 * block_min)).astype(int)
    ub = np.unique(blocks)
    rng = np.random.default_rng(seed)
    base = M.auc(truth, p_b) - M.auc(truth, p_a)
    ds = []
    groups = {b: np.flatnonzero(blocks == b) for b in ub}
    for _ in range(reps):
        ii = np.concatenate([groups[b] for b in rng.choice(ub, len(ub), replace=True)])
        a, b = M.auc(truth[ii], p_a[ii]), M.auc(truth[ii], p_b[ii])
        if not (np.isnan(a) or np.isnan(b)):
            ds.append(b - a)
    lo, hi = (np.percentile(ds, [2.5, 97.5]) if ds else (np.nan, np.nan))
    return base, lo, hi


def summarize(res, cfg, event, target, h, kind):
    rows = []
    inst = cfg["instruments"][target]
    truth, ret = res["truth"], res["ret"]
    for (mname, fset), p in res["pred"].items():
        row = dict(event=event, target=root(target), horizon_min=h, kind=kind,
                   model=MODEL_NAMES[mname], features=fset, n_test=len(truth),
                   auc=M.auc(truth, p), hit_rate=M.hit_rate(truth, p))
        if kind == "direction":
            price = np.full(len(ret), 1.0)  # per-trade move in ticks needs the price; approximate with returns
            row.update(M.pnl(ret, _price_proxy(cfg, target, res), p, h, inst["tick"], inst["tick_value"],
                             cfg["backtest"]["cost_ticks_round_trip"]))
        if fset == KALSHI_SET and (mname, BASE_SET) in res["pred"]:
            d, lo, hi = block_bootstrap_delta(truth, res["pred"][(mname, BASE_SET)], p, res["times"])
            row.update(auc_gain_vs_base=d, gain_ci_lo=lo, gain_ci_hi=hi)
        rows.append(row)
    return rows


def _price_proxy(cfg, target, res):
    return res.get("price", np.full(len(res["ret"]), cfg["instruments"][target].get("ref_price", 1.0)))


def cross_event(panels, cfgs, names, target_roots, h, models, seed=0):
    """Train on event A (whole window), test on event B's night, sign-free features only, magnitude label."""
    rows = []
    built = {}
    for name, panel, cfg in zip(names, panels, cfgs):
        lags = cfg["backtest"]["lags_min"]
        for tr_ in target_roots:
            tgt = next(s for s in cfg["instruments"] if root(s) == tr_)
            X = make_features(panel, tgt, lags, ("cme", "time", "generic"), cfg)
            gcme = generic_cme_columns(X) + ["tau_min", "min_since_marker", "markers_passed"]
            gpm = [c for c in X if c.startswith("g_")]
            y = make_label(panel, tgt, h)
            ratio = _big_move_label(y, X["rv_tgt_60"], h)
            ok = ratio.notna() & X[gcme].notna().all(axis=1)
            night = cfg["backtest"]["walkforward"]["night"]
            in_night = (panel.index >= _ts(night[0])) & (panel.index < _ts(night[1]))
            built[(name, tr_)] = (X, gcme, gpm, ratio, ok.values, in_night)
    for a in names:
        for b in names:
            if a == b:
                continue
            for tr_ in target_roots:
                Xa, gcme, gpm, ra, oka, _ = built[(a, tr_)]
                Xb, _, _, rb, okb, nb = built[(b, tr_)]
                thr = np.nanmedian(ra[oka].values)
                ytr = (ra[oka] > thr).astype(int).values
                te = okb & nb
                yte = np.where(rb[te].values > np.nanmedian(rb[okb & ~nb].values), 1.0, -1.0)
                pr = {}
                for mname in models:
                    if mname == "prior":
                        continue
                    for fs_name, cols in (("generic CME + time", gcme), ("generic CME + time + Kalshi", gcme + gpm)):
                        m = make_model(mname, seed)
                        if m is None:
                            continue
                        m.fit(Xa.loc[oka, cols].values, ytr)
                        p = m.predict_proba_up(Xb.loc[te, cols].values)
                        pr[(mname, fs_name)] = p
                        rows.append(dict(train=a, test=b, target=tr_, horizon_min=h, model=MODEL_NAMES[mname],
                                         features=fs_name, n_test=int(te.sum()), auc=M.auc(yte, p)))
                times = Xb.index[te]
                for mname in models:
                    ka, kb = (mname, "generic CME + time"), (mname, "generic CME + time + Kalshi")
                    if ka in pr and kb in pr:
                        d, lo, hi = block_bootstrap_delta(yte, pr[ka], pr[kb], times.values)
                        for rr in rows[::-1]:
                            if rr["train"] == a and rr["test"] == b and rr["target"] == tr_ and \
                               rr["model"] == MODEL_NAMES[mname] and rr["features"].endswith("Kalshi") and \
                               rr["horizon_min"] == h:
                                rr.update(auc_gain_vs_base=d, gain_ci_lo=lo, gain_ci_hi=hi); break
    return rows


def _one(panel, cfg, event, target, h, kind, models):
    t0 = time.time()
    res = walk_forward(panel, cfg, target, h, models, kind)
    if res is None:
        return [], f"  {event} {target} h={h} {kind}: no test rows"
    res["price"] = panel.loc[pd.DatetimeIndex(res["times"]), f"{target}_close"].values
    return summarize(res, cfg, event, target, h, kind), \
        f"  {event} {target} h={h} {kind}: n={len(res['truth'])} ({time.time() - t0:.0f}s)"


def run_event(panel, cfg, event, models, horizons, kinds=("direction", "magnitude"), log=print, n_jobs=2):
    from joblib import Parallel, delayed
    tasks = [(t, h, k) for t in cfg["backtest"]["targets"] for h in horizons for k in kinds]
    rows = []
    for r, msg in Parallel(n_jobs=n_jobs, return_as="generator")(
            delayed(_one)(panel, cfg, event, t, h, k, models) for t, h, k in tasks):
        rows += r
        log(msg)
    return rows
