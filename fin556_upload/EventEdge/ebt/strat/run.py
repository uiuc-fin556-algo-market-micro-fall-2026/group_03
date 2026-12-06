"""Driver: calibrate every strategy on pre-event data, freeze the parameters, test on the event.

    python run.py configs/strategies_2026.yaml
Outputs in results/<id>/ (see summary.md there).
"""
from __future__ import annotations

import itertools
import json
import time
from dataclasses import replace
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ..data import build_panel, load_config
from ..features import root
from . import analysis as A
from .bars import one_second_bars
from ..metrics import auc
from .engine import SPECS, metrics, objective, window_mask
from .strategies import (news_reaction, news_times, ofi_momentum, ofi_signal, pair_beta, pair_reversion,
                         scenario_gap)


def _ts(x):
    t = pd.Timestamp(x)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


def _sym(cfg, r):
    return next(s for s in cfg["instruments"] if root(s) == r)


def _by_window(trades, windows):
    out = {}
    for name, (a, b) in windows.items():
        if trades is None or not len(trades) or "entry_time" not in trades:
            out[name] = metrics(None)
            continue
        m = (trades.entry_time >= a) & (trades.entry_time < b)
        out[name] = metrics(trades[m])
    return out


def _grid(spec: dict, keys):
    return [dict(zip(keys, v)) for v in itertools.product(*[spec[k] for k in keys])]


def _flatten(params, perwin):
    row = dict(params)
    for w, m in perwin.items():
        for k, v in m.items():
            row[f"{w}.{k}"] = v
    return row


def _pick(rows, calib="calibration", min_trades=50):
    best, score = None, -np.inf
    for r in rows:
        m = {k.split(".", 1)[1]: v for k, v in r.items() if k.startswith(calib + ".")}
        s = objective(m, min_trades)
        if s > score:
            best, score = r, s
    return best, score


def _equity(trade_sets: dict, windows, markers, path, title):
    fig, ax = plt.subplots(figsize=(14, 4.5))
    for label, tr in trade_sets.items():
        if tr is None or not len(tr):
            continue
        t = tr.sort_values("exit_time")
        ax.step(t.exit_time, t.net_usd.cumsum(), where="post", label=f"{label} ({len(t)} trades)", lw=1.2)
    colors = ["#cccccc", "#ffdddd", "#ffeecc", "#ddeeff"]
    for (name, (a, b)), c in zip(windows.items(), colors):
        ax.axvspan(a, b, color=c, alpha=0.5, label=name)
    for m in markers:
        ax.axvline(_ts(m), color="grey", lw=0.5, ls=":")
    ax.axhline(0, color="k", lw=0.6)
    ax.set_ylabel("cumulative net P&L, USD per 1 contract"); ax.set_title(title); ax.legend(fontsize=7, ncol=2)
    fig.tight_layout(); fig.savefig(path, dpi=120); plt.close(fig)


def _heat(grid_df, x, y, val, fix: dict, path, title):
    d = grid_df
    for k, v in fix.items():
        d = d[d[k] == v]
    if d.empty:
        return
    piv = d.pivot_table(index=y, columns=x, values=val, aggfunc="mean")
    fig, ax = plt.subplots(figsize=(5.5, 4))
    lim = np.nanmax(np.abs(piv.values)) or 1
    im = ax.imshow(piv.values, cmap="RdYlGn", vmin=-lim, vmax=lim, aspect="auto")
    ax.set_xticks(range(len(piv.columns)), piv.columns); ax.set_yticks(range(len(piv.index)), piv.index)
    ax.set_xlabel(x); ax.set_ylabel(y)
    for i in range(piv.shape[0]):
        for j in range(piv.shape[1]):
            v = piv.values[i, j]
            if np.isfinite(v):
                ax.text(j, i, f"{v:,.0f}", ha="center", va="center", fontsize=7)
    fig.colorbar(im, ax=ax); ax.set_title(title, fontsize=8)
    fig.tight_layout(); fig.savefig(path, dpi=120); plt.close(fig)


def run_strategies(cfg: dict, out: Path, data_root=None):
    t_start = time.time()
    here = Path(cfg["_config_path"]).parent.parent
    log_f = open(out / "progress.log", "w")

    def log(msg):
        s = f"[{time.time() - t_start:6.0f}s] {msg}"
        print(s, flush=True); log_f.write(s + "\n"); log_f.flush()

    ev = load_config(here / cfg["event_config"], data_root)
    ev["window"]["end"] = cfg["cme_end"]
    prior = load_config(here / cfg["prior_event_config"], data_root)
    P26, P24 = build_panel(ev), build_panel(prior)
    W = {k: tuple(map(_ts, v)) for k, v in cfg["windows"].items()}
    markers26 = list(ev["event"]["markers"].values())
    from .engine import specs_for
    specs = specs_for(cfg["costs"].get("fee_profile"), cfg["costs"]["fee_usd_round_trip"])
    root_dir = ev["_data_root"]
    log(f"panels 2026 {P26.shape}, 2024 {P24.shape}")
    report = {"windows": {k: [str(a), str(b)] for k, (a, b) in W.items()}}

    # ---------- volatility warning ----------
    vw = cfg["vol_warning"]
    hot_min, vol_rows = {}, []
    for r in vw["instruments"]:
        X26, r26 = A.vol_dataset(P26, ev, _sym(ev, r), vw["horizon_min"])
        X24, r24 = A.vol_dataset(P24, prior, _sym(prior, r), vw["horizon_min"])
        cal = window_mask(X26.index, W["calibration"])
        model, cols, thr = A.train_vol_warning([(X24, r24), (X26[cal], r26[cal])], vw["horizon_min"])
        pred = A.predict_vol(model, X26)
        gate_thr = float(np.nanmedian(pred[cal]))
        hot_min[r] = (pred >= gate_thr)
        for name, win in W.items():
            m = window_mask(X26.index, win) & pred.notna().values & r26.notna().values
            y = np.where(r26[m] > thr, 1.0, -1.0)
            vol_rows.append(dict(instrument=r, window=name, n=int(m.sum()), auc=auc(y, pred[m].values),
                                 share_predicted_hot=float(hot_min[r][m].mean()),
                                 realised_big_share=float((y > 0).mean())))
        A.plot_vol_warning(pred, r26, thr, {k: v for k, v in W.items() if k != "calibration"}, markers26,
                           out / f"vol_warning_{r}.png", f"Volatility warning {r}: trained on 2024 + 2026 pre-event")
    vol_df = pd.DataFrame(vol_rows); vol_df.to_csv(out / "vol_warning_auc.csv", index=False)
    log("vol warning done")

    # ---------- 1-second bars ----------
    bars = {r: one_second_bars(root_dir / f) for r, f in cfg["ticks"].items()}
    hot_sec = {}
    for r, b in bars.items():
        hm = hot_min.get(r, hot_min.get("ES"))
        hm = hm.shift(1, freq="1min")                      # minute m's forecast is usable from minute m+1
        hot_sec[r] = hm.reindex(b.index, method="ffill").fillna(False).astype(bool).values
    log("bars done")

    # ---------- S1 ----------
    c1 = cfg["s1_ofi_momentum"]
    s1_rows, s1_best = [], {}
    for r in c1["instruments"]:
        b = bars[r]
        zc = {N: ofi_signal(b, N) for N in c1["N"]}
        rows = []
        for p in _grid(c1, ["N", "theta", "H", "mode", "gate"]):
            tr = ofi_momentum(b, specs[r], z_cache=zc, hot=hot_sec[r], **p)
            rows.append(_flatten(dict(instrument=r, **p), _by_window(tr, W)))
        best, score = _pick(rows, min_trades=c1["min_trades"])
        s1_rows += rows
        if best is not None:
            p = {k: best[k] for k in ["N", "theta", "H", "mode", "gate"]}
            s1_best[r] = (p, ofi_momentum(b, specs[r], z_cache=zc, hot=hot_sec[r], **p))
        log(f"S1 {r} done, best {best and {k: best[k] for k in ['N','theta','H','mode','gate']}}")
    s1 = pd.DataFrame(s1_rows); s1.to_csv(out / "s1_grid.csv", index=False)

    # ---------- S2 ----------
    c2 = cfg["s2_pair_reversion"]
    s2_rows, s2_best = [], {}
    for a_, b_ in c2["pairs"]:
        ba = bars[a_]; bb = bars[b_].reindex(ba.index)
        beta = pair_beta(ba, bb, window_mask(ba.index, W["calibration"]))
        rows = []
        for p in _grid(c2, ["L", "theta", "Hmax", "gate"]):
            tr = pair_reversion(ba, bb, specs[a_], specs[b_], beta, hot=hot_sec["ES"], **p)
            rows.append(_flatten(dict(pair=f"{a_}-{b_}", beta=beta, **p), _by_window(tr, W)))
        best, _ = _pick(rows, min_trades=c2["min_trades"])
        s2_rows += rows
        if best is not None:
            p = {k: best[k] for k in ["L", "theta", "Hmax", "gate"]}
            s2_best[f"{a_}-{b_}"] = (dict(beta=beta, **p),
                                     pair_reversion(ba, bb, specs[a_], specs[b_], beta, hot=hot_sec["ES"], **p))
        log(f"S2 {a_}-{b_} done (beta {beta:.3f})")
    s2 = pd.DataFrame(s2_rows); s2.to_csv(out / "s2_grid.csv", index=False)

    # ---------- S3 / S4 (1-minute, calibrated on 2024) ----------
    n24 = tuple(map(_ts, prior["backtest"]["walkforward"]["night"]))
    W24 = {"calibration_2024_night": n24}
    W26 = {k: v for k, v in W.items() if k != "calibration"}
    p24, p26 = P24[f"{prior['main_signal']}_p"], P26[f"{ev['main_signal']}_p"]
    m24, m26 = window_mask(P24.index, n24), window_mask(P26.index, W["night_kalshi"])

    c3 = cfg["s3_scenario_gap"]
    s3_rows, s3_best = [], {}
    for r in c3["instruments"]:
        c24, c26 = P24[f"{_sym(prior, r)}_close"], P26[f"{_sym(ev, r)}_close"]
        rows = []
        for p in _grid(c3, ["W", "kappa", "H", "tmin"]):
            tr24 = scenario_gap(c24, p24, specs[r], trade_mask=m24, **p)
            tr26 = scenario_gap(c26, p26, specs[r], trade_mask=m26, **p)
            rows.append(_flatten(dict(instrument=r, **p), {**_by_window(tr24, W24), **_by_window(tr26, W26)}))
        best, _ = _pick(rows, calib="calibration_2024_night", min_trades=c3["min_trades"])
        s3_rows += rows
        if best is not None:
            p = {k: best[k] for k in ["W", "kappa", "H", "tmin"]}
            s3_best[r] = (p, scenario_gap(c24, p24, specs[r], trade_mask=m24, **p),
                          scenario_gap(c26, p26, specs[r], trade_mask=m26, **p))
    s3 = pd.DataFrame(s3_rows); s3.to_csv(out / "s3_grid.csv", index=False)
    log("S3 done")

    c4 = cfg["s4_news_reaction"]
    mk24 = list(prior["event"]["markers"].values())
    rows, cache = [], {}
    for p in _grid(c4, ["k", "c", "H", "mode", "jump"]):
        if p["jump"] not in cache:
            cache[p["jump"]] = (news_times(p24, mk24, p["jump"], mask=m24), news_times(p26, markers26, p["jump"], mask=m26))
        nw24, nw26 = cache[p["jump"]]
        t24 = pd.concat([news_reaction(P24[f"{_sym(prior, r)}_close"], specs[r], nw24, p["k"], p["c"], p["H"], p["mode"]).assign(instrument=r)
                         for r in c4["instruments"]], ignore_index=True)
        t26 = pd.concat([news_reaction(P26[f"{_sym(ev, r)}_close"], specs[r], nw26, p["k"], p["c"], p["H"], p["mode"]).assign(instrument=r)
                         for r in c4["instruments"]], ignore_index=True)
        rows.append(_flatten(dict(p, n_news_2024=len(nw24), n_news_2026=len(nw26)),
                             {**_by_window(t24, W24), **_by_window(t26, W26)}))
    s4 = pd.DataFrame(rows); s4.to_csv(out / "s4_grid.csv", index=False)
    best4, _ = _pick(rows, calib="calibration_2024_night", min_trades=c4["min_trades"])
    s4_best = None
    if best4 is not None:
        p = {k: best4[k] for k in ["k", "c", "H", "mode", "jump"]}
        nw24, nw26 = cache[p["jump"]]
        mk = lambda P, cfg_, nw: pd.concat([news_reaction(P[f"{_sym(cfg_, r)}_close"], specs[r], nw, p["k"], p["c"], p["H"], p["mode"]).assign(instrument=r)
                                            for r in c4["instruments"]], ignore_index=True)
        s4_best = (p, mk(P24, prior, nw24), mk(P26, ev, nw26), nw24, nw26)
    log("S4 done")

    # ---------- reaction paths + scenario pricing ----------
    paths = {"election_2024": A.reaction_paths(P24, news_times(p24, mk24, 0.03, mask=m24)),
             "midterms_2026": A.reaction_paths(P26, news_times(p26, markers26, 0.03, mask=m26))}
    A.plot_paths(paths, out / "reaction_paths.png")
    ps = pd.concat([A.path_summary(P).assign(event=e) for e, P in paths.items() if not P.empty])
    ps.to_csv(out / "reaction_path_summary.csv", index=False)
    sc26 = A.scenario_table(P26, ev["main_signal"], W["night_kalshi"])
    sc24 = A.scenario_table(P24, prior["main_signal"], n24)
    sc26.to_csv(out / "scenario_pricing_2026.csv", index=False); sc24.to_csv(out / "scenario_pricing_2024.csv", index=False)
    log("paths + scenario pricing done")

    # ---------- plots + trades ----------
    wins_plot = {k: v for k, v in W.items()}
    _equity({f"S1 {r} {p}": t for r, (p, t) in s1_best.items()}, wins_plot, markers26, out / "s1_equity.png",
            "S1 order-flow strategy, parameters fixed on the calibration window (grey)")
    _equity({f"S2 {k}": t for k, (p, t) in s2_best.items()}, wins_plot, markers26, out / "s2_equity.png",
            "S2 pair mean reversion, parameters fixed on the calibration window (grey)")
    _equity({f"S3 {r}": t26 for r, (p, t24, t26) in s3_best.items()},
            {k: v for k, v in W.items() if k == "night_kalshi"}, markers26, out / "s3_equity_2026.png",
            "S3 scenario-gap on the 2026 night, parameters fixed on the 2024 night")
    if s4_best:
        _equity({"S4 all instruments": s4_best[2]}, {"night_kalshi": W["night_kalshi"]}, markers26,
                out / "s4_equity_2026.png", f"S4 news reaction on the 2026 night, params from 2024: {s4_best[0]}")
    if s4_best:
        s4_best[1].to_csv(out / "s4_trades_2024.csv", index=False)
        s4_best[2].to_csv(out / "s4_trades_2026.csv", index=False)
    for r, (p, t) in s1_best.items():
        t.to_csv(out / f"s1_trades_{r}.csv", index=False)
    for k, (p, t) in s2_best.items():
        t.to_csv(out / f"s2_trades_{k}.csv", index=False)
    for r in ("ES", "NQ"):
        if not s1.empty:
            bp = s1_best.get(r, ({},))[0]
            if bp:
                for w in ("calibration", "night_kalshi", "post_event"):
                    _heat(s1[s1.instrument == r], "H", "theta", f"{w}.net_usd",
                          {"N": bp["N"], "mode": bp["mode"], "gate": bp["gate"]},
                          out / f"s1_heat_{r}_{w}.png", f"S1 {r} net USD, {w} (N={bp['N']}, mode={bp['mode']}, gate={bp['gate']})")

    write_summary(out, W, vol_df, s1, s1_best, s2, s2_best, s3, s3_best, s4, s4_best, ps, sc26, sc24)
    log("done")


def _metric_table(best_items, windows, extra=None):
    rows = []
    for name, (params, trades) in best_items.items():
        for w, m in _by_window(trades, windows).items():
            rows.append(dict(strategy=name, window=w, params=json.dumps({k: (round(v, 3) if isinstance(v, float) else v) for k, v in params.items()}),
                             **{k: m[k] for k in ("n_trades", "net_usd", "win_rate", "avg_net_usd", "t_stat", "max_dd_usd")}))
    return pd.DataFrame(rows)


def _robust(grid, windows, group=None):
    """For every parameter set in the grid: share that made money and median P&L, per window."""
    rows = []
    gb = grid.groupby(group) if group else [("all", grid)]
    for g, d in gb:
        for w in windows:
            c = f"{w}.net_usd"
            if c in d:
                rows.append(dict(group=g, window=w, n_param_sets=len(d), share_profitable=(d[c] > 0).mean(),
                                 median_net_usd=d[c].median(), best_net_usd=d[c].max(), worst_net_usd=d[c].min()))
    return pd.DataFrame(rows)


def write_summary(out, W, vol_df, s1, s1_best, s2, s2_best, s3, s3_best, s4, s4_best, ps, sc26, sc24):
    def f(d):
        if d is None or not len(d):
            return "(none)"
        d = d.copy()
        for c in d.select_dtypes("number"):
            d[c] = d[c].round(3)
        return d.to_markdown(index=False)
    L = ["# Trading strategies: parameters fixed before the 2026 midterm night, tested on it", "",
         "Windows (UTC): " + "; ".join(f"`{k}` {a:%m-%d %H:%M} -> {b:%m-%d %H:%M}" for k, (a, b) in W.items()), "",
         "Costs: buy at mid + max(half-tick, half the observed spread), sell at mid - the same, so at least one tick per",
         "round trip, plus $2.5 per contract. P&L is per 1 contract (S2: per 1 contract of the first leg, hedged).", ""]
    # scoreboard: chosen parameters, calibration vs out-of-sample
    sb = []
    def add(name, cal_m, oos):
        row = dict(strategy=name, calib_trades=cal_m["n_trades"], calib_net_usd=cal_m["net_usd"], calib_t=cal_m["t_stat"])
        for w, m in oos.items():
            row[f"{w}_trades"] = m["n_trades"]; row[f"{w}_net_usd"] = m["net_usd"]
        sb.append(row)
    oosw = {k: v for k, v in W.items() if k != "calibration"}
    for r, (p, t) in s1_best.items():
        bw = _by_window(t, W); add(f"S1 order flow {r}", bw["calibration"], {k: bw[k] for k in oosw})
    for k_, (p, t) in s2_best.items():
        bw = _by_window(t, W); add(f"S2 pair {k_}", bw["calibration"], {k: bw[k] for k in oosw})
    for r, (p, t24, t26) in s3_best.items():
        add(f"S3 scenario gap {r}", metrics(t24), {"night_kalshi": metrics(t26)})
    if s4_best:
        add("S4 news reaction (6 instruments)", metrics(s4_best[1]), {"night_kalshi": metrics(s4_best[2])})
    L += ["## Scoreboard (chosen parameters; calibration = in-sample, other columns = out-of-sample)", "",
          "S1, S2 calibrated on 2026 pre-event days; S3, S4 calibrated on the 2024 election night.", "",
          pd.DataFrame(sb).round(2).to_markdown(index=False), ""]
    L += ["## Volatility warning (trained on 2024 + 2026 pre-event; AUC of 'big move in the next 5 min')", "", f(vol_df), ""]
    L += ["## S1 order-flow momentum (1-second): chosen parameters, every window", "",
          f(_metric_table({f"S1 {r}": v for r, v in s1_best.items()}, W)), "",
          "Robustness: of all parameter sets in the grid, how many made money in each window", "",
          f(_robust(s1, W, "instrument")), ""]
    L += ["## S2 pair mean reversion (1-second)", "",
          f(_metric_table({f"S2 {k}": v for k, v in s2_best.items()}, W)), "", f(_robust(s2, W, "pair")), ""]
    W24 = {"calibration_2024_night": None}
    w3 = ["calibration_2024_night", "night_kalshi"]
    if s3_best:
        rows = []
        for r, (p, t24, t26) in s3_best.items():
            for w, t in (("calibration_2024_night", t24), ("night_kalshi", t26)):
                m = metrics(t)
                rows.append(dict(strategy=f"S3 {r}", window=w, params=json.dumps(p), **{k: m[k] for k in ("n_trades", "net_usd", "win_rate", "avg_net_usd", "t_stat")}))
        L += ["## S3 scenario-gap (1-minute; calibrated on the 2024 night, tested on the 2026 night)", "", f(pd.DataFrame(rows)), "",
              f(_robust(s3, w3, "instrument")), ""]
    if s4_best:
        p, t24, t26, nw24, nw26 = s4_best
        rows = []
        for w, t in (("calibration_2024_night", t24), ("night_kalshi", t26)):
            for inst, g in [("all", t)] + (list(t.groupby("instrument")) if len(t) else []):
                m = metrics(g)
                rows.append(dict(window=w, instrument=inst, **{k: m[k] for k in ("n_trades", "net_usd", "win_rate", "avg_net_usd", "t_stat")}))
        L += [f"## S4 news reaction (1-minute; calibrated on 2024, tested on 2026). Params: `{p}`; news: {len(nw24)} (2024), {len(nw26)} (2026)", "",
              f(pd.DataFrame(rows)), "", f(_robust(s4, w3)), ""]
    L += ["## Reaction paths after news (signed by the first 3-minute move; extra > 0 = continuation)", "", f(ps), "",
          "## Scenario pricing, 2026 night (beta = bp per full 0 -> 1 move in P(Democrats win the Senate))", "",
          f(sc26[sc26.instrument.isin(["ES", "NQ", "ZN"])] if len(sc26) else sc26), "",
          "## Scenario pricing, 2024 night (P(Trump wins))", "", f(sc24[sc24.instrument.isin(["ES", "NQ", "ZN"])] if len(sc24) else sc24), ""]
    (out / "summary.md").write_text("\n".join(L))
