"""Backtest A v2 driver: walk-forward on every event + cross-event, all models, one summary."""
from __future__ import annotations

import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .backtest_wf import BASE_SET, KALSHI_SET, cross_event, run_event
from .data import build_panel, load_config


def run_multi(mcfg: dict, out: Path, data_root=None):
    here = Path(mcfg["_config_path"]).parent.parent
    t0 = time.time()
    log_f = open(out / "progress.log", "w")

    def log(msg):
        line = f"[{time.time() - t0:6.0f}s] {msg}"
        print(line, flush=True); log_f.write(line + "\n"); log_f.flush()

    cfgs, panels, names = [], [], []
    for c in mcfg["events"]:
        cfg = load_config(here / c, data_root)
        panels.append(build_panel(cfg)); cfgs.append(cfg); names.append(cfg["event"]["id"])
        log(f"panel {names[-1]} {panels[-1].shape}")
    models, hs = mcfg["models"], mcfg["horizons_min"]

    rows = []
    for panel, cfg, name in zip(panels, cfgs, names):
        rows += run_event(panel, cfg, name, models, hs, log=log)
        pd.DataFrame(rows).to_csv(out / "walkforward_results.csv", index=False)
    wf = pd.DataFrame(rows)

    xr = []
    for h in hs:
        xr += cross_event(panels, cfgs, names, mcfg["cross_event_targets"], h, models)
        log(f"cross-event h={h} done")
        pd.DataFrame(xr).to_csv(out / "cross_event_results.csv", index=False)
    xe = pd.DataFrame(xr)
    write_summary(wf, xe, out, mcfg)
    log("done")


def _gain_table(df, by):
    """Mean AUC with and without Kalshi per group, mean gain, and how many runs had a gain whose 95% CI > 0."""
    base_name = [f for f in df.features.unique() if not f.endswith("Kalshi")]
    k = df[df.features.str.endswith("Kalshi")].copy()
    b = df[df.features.isin(base_name)]
    key = [c for c in ("event", "train", "test", "target", "horizon_min", "kind", "model") if c in df]
    m = k.merge(b[key + ["auc"]], on=key, suffixes=("_kalshi", "_base"))
    g = m.groupby(by).agg(runs=("auc_kalshi", "size"), auc_base=("auc_base", "mean"),
                          auc_kalshi=("auc_kalshi", "mean"), gain=("auc_gain_vs_base", "mean"),
                          gain_ci_above_0=("gain_ci_lo", lambda s: int((s > 0).sum())),
                          gain_ci_below_0=("gain_ci_hi", lambda s: int((s < 0).sum())))
    return g.round(3)


def _bar(df, by_event_col, title, path):
    evs = df[by_event_col].unique()
    fig, axes = plt.subplots(1, len(evs), figsize=(7 * len(evs), 4.2), squeeze=False)
    for ax, ev in zip(axes[0], evs):
        d = df[df[by_event_col] == ev]
        d = d[d.features.isin([BASE_SET, KALSHI_SET, "generic CME + time", "generic CME + time + Kalshi"])]
        piv = d.groupby(["model", "features"]).auc.mean().unstack()
        piv.plot.bar(ax=ax, rot=30, width=0.8)
        ax.axhline(0.5, color="k", lw=0.8); ax.set_ylim(0.4, max(0.7, np.nanmax(piv.values) + 0.02))
        ax.set_title(f"{title}: {ev}"); ax.set_ylabel("mean AUC (0.5 = no information)"); ax.legend(fontsize=7)
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def write_summary(wf, xe, out, mcfg):
    L = ["# Backtest A v2: walk-forward + cross-event", "",
         "Walk-forward: expanding window, refit every hour on all rows whose labels are known, predict the next hour.",
         "`gain` = AUC(CME + time + Kalshi) - AUC(CME + time), same model and rows. `gain_ci_above_0` = runs whose "
         "95% block-bootstrap interval is entirely above 0 (Kalshi helped beyond doubt); `below_0` = clearly hurt.",
         "The `time` block (minutes since polls closed, since the last race call, calls so far) is in BOTH sets, so a "
         "Kalshi gain cannot come from Kalshi activity standing in for the clock.", ""]
    for kind in ("direction", "magnitude"):
        d = wf[wf.kind == kind]
        if d.empty:
            continue
        L += [f"## Walk-forward, {kind}: by event and model", "",
              _gain_table(d, ["event", "model"]).reset_index().to_markdown(index=False), ""]
        L += [f"## Walk-forward, {kind}: by event and target", "",
              _gain_table(d, ["event", "target"]).reset_index().to_markdown(index=False), ""]
        others = d[~d.features.isin([BASE_SET, KALSHI_SET])].groupby(["event", "features"]).auc.mean().round(3)
        L += [f"## Walk-forward, {kind}: other feature sets (mean AUC)", "", others.reset_index().to_markdown(index=False), ""]
        _bar(d, "event", f"walk-forward {kind}", out / f"wf_{kind}_auc.png")
    if not xe.empty:
        L += ["## Cross-event, magnitude (train on one election, test on the other's night)", "",
              _gain_table(xe, ["train", "test", "model"]).reset_index().to_markdown(index=False), "",
              _gain_table(xe, ["train", "test", "target"]).reset_index().to_markdown(index=False), ""]
        xe2 = xe.assign(event=xe.train + " -> " + xe.test)
        _bar(xe2, "event", "cross-event magnitude", out / "cross_event_auc.png")
    if "net_ticks" in wf:
        d = wf[(wf.kind == "direction") & wf.features.isin([BASE_SET, KALSHI_SET])]
        L += ["## Walk-forward direction: net ticks after 1 tick per round trip (sum over targets and horizons)", "",
              d.groupby(["event", "model", "features"]).net_ticks.sum().round(0).unstack().reset_index().to_markdown(index=False), ""]
    (out / "summary.md").write_text("\n".join(L))
