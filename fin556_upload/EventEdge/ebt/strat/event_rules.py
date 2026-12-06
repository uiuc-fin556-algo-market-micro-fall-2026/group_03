"""S5 follow-then-fade, tested event by event: parameters always chosen on PAST events only.

Rule (1-minute bars, per instrument, per news time m):
  1. watch the first k minutes: r = log(close[m+k-1] / close[m-1]); skip if |r| <= c * sigma * sqrt(k)
     (sigma = 1-minute vol over the 60 minutes before m)
  2. follow: trade sign(r) from bar m+k for H1 minutes            (H1 = 0: skip this leg)
  3. fade:   then trade -sign(r) for H2 minutes                    (H2 = 0: skip this leg)
Each leg pays at least one tick per round trip plus the fee. H1 > 0, H2 = 0 is pure momentum; H1 = 0, H2 > 0 is
pure reversal; both > 0 is "continuation, then reversal".

Events: 2024 election night, the 15 FOMC days of 2025-2026 (statement 14:00 ET, press conference 14:30 ET),
2026 midterm night. Election news = scheduled poll closings / race calls + Kalshi jumps (>= 5 points in 3 min).

Rolling test: events in time order; for event i, the parameter set with the best t-statistic of mean P&L per trade
over events 0..i-1 (pooled over instruments) is applied, unchanged, to event i.
"""
from __future__ import annotations

import itertools
import json
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ..data import build_panel, load_config
from ..features import root
from .engine import SPECS, metrics, objective, simulate, window_mask
from .strategies import news_times
from . import analysis as A

NY = ZoneInfo("America/New_York")


def _ts(x):
    t = pd.Timestamp(x)
    return t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")


# ---------------- events ----------------
def fomc_events(dates, folder: Path, roots):
    ev = []
    for d in map(str, dates):
        day = datetime.fromisoformat(d).date()
        news = [pd.Timestamp(datetime.combine(day, time(14, 0), NY)).tz_convert("UTC"),
                pd.Timestamp(datetime.combine(day, time(14, 30), NY)).tz_convert("UTC")]
        closes = {}
        for r in roots:
            f = folder / f"ohlcv-1m_{r}_{d.replace('-', '')}.parquet"
            if f.exists():
                s = pd.read_parquet(f)["close"]
                s.index = s.index.tz_convert("UTC")
                closes[r] = s
        if not closes:
            continue
        df = pd.DataFrame(closes)
        df = df.reindex(pd.date_range(df.index[0], df.index[-1], freq="1min")).ffill(limit=3)
        ev.append(dict(id=f"fomc_{d}", type="fomc", time=news[0], closes=df, news=news))
    return ev


def election_event(cfg, roots, jump=0.05):
    P = build_panel(cfg)
    night = tuple(map(_ts, cfg["backtest"]["walkforward"]["night"]))
    mask = window_mask(P.index, night)
    news = news_times(P[f"{cfg['main_signal']}_p"], list(cfg["event"]["markers"].values()), jump, mask=mask)
    closes = pd.DataFrame({root(s): P[f"{s}_close"] for s in cfg["instruments"] if root(s) in roots})
    return dict(id=cfg["event"]["id"], type="election", time=news[0] if news else night[0], closes=closes, news=news)


# ---------------- the rule ----------------
def follow_then_fade(close: pd.Series, spec, news, k, c, H1, H2):
    lc = np.log(close.values)
    sig = pd.Series(lc, index=close.index).diff().rolling(60, min_periods=20).std().values
    hs = np.full(len(lc), spec.tick / 2)
    pos = close.index.get_indexer(pd.DatetimeIndex(news))
    rows = []
    for n_i, m in enumerate(pos):
        if m < 1 or m + k + H1 + H2 >= len(lc):
            continue
        r = lc[m + k - 1] - lc[m - 1]
        s = sig[m - 1]
        if not np.isfinite(r) or not np.isfinite(s) or abs(r) <= c * s * np.sqrt(k) or r == 0:
            continue
        d = int(np.sign(r))
        dec = m + k - 1                                   # decision at the end of this bar
        for leg, (dd, H, start) in enumerate(((d, H1, dec), (-d, H2, dec + H1))):
            if H == 0:
                continue
            t = simulate(close.values, hs, np.array([start]), np.array([dd]), H, spec, index=close.index)
            if len(t):
                t["leg"] = "follow" if leg == 0 else "fade"
                t["news_i"] = n_i
                rows.append(t)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def run_rule(event, p, specs):
    parts = []
    for r in event["closes"]:
        t = follow_then_fade(event["closes"][r], specs[r], event["news"], p["k"], p["c"], p["H1"], p["H2"])
        if len(t):
            parts.append(t.assign(instrument=r, event=event["id"], event_type=event["type"]))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def grid(spec):
    out = []
    for k, c, H1, H2 in itertools.product(spec["k"], spec["c"], spec["H1"], spec["H2"]):
        if H1 == 0 and H2 == 0:
            continue
        out.append(dict(k=k, c=c, H1=H1, H2=H2))
    return out


# ---------------- driver ----------------
def run_event_rules(cfg, out: Path, data_root=None):
    here = Path(cfg["_config_path"]).parent.parent
    root_dir = Path(data_root) if data_root else here.parent
    roots = cfg["instruments"]
    from .engine import specs_for
    allspecs = specs_for(cfg.get("fee_profile"), cfg["fee_usd_round_trip"])
    specs = {r: allspecs[r] for r in roots}
    events = [election_event(load_config(here / c, data_root), roots, cfg["election_jump"]) for c in cfg["elections"]]
    events += fomc_events(cfg["fomc_dates"], root_dir / cfg["fomc_folder"], roots)
    events = sorted(events, key=lambda e: e["time"])
    print("events:", [(e["id"], len(e["news"])) for e in events], flush=True)

    G = grid(cfg["grid"])
    # every parameter set on every event (cached: rolling selection reuses it)
    table = {}
    for gi, p in enumerate(G):
        for e in events:
            table[(gi, e["id"])] = run_rule(e, p, specs)
    rows = []
    for gi, p in enumerate(G):
        for e in events:
            m = metrics(table[(gi, e["id"])])
            rows.append(dict(**p, event=e["id"], event_type=e["type"], **{k: m[k] for k in ("n_trades", "net_usd", "win_rate", "t_stat")}))
    full = pd.DataFrame(rows); full.to_csv(out / "s5_grid_by_event.csv", index=False)

    # rolling selection: all past events, and same-type past events
    oos = []
    for mode in ("all_past_events", "same_type_past_events"):
        for i, e in enumerate(events):
            past = [x for x in events[:i] if mode == "all_past_events" or x["type"] == e["type"]]
            need = cfg["min_past_events"]["all"] if mode == "all_past_events" else cfg["min_past_events"][e["type"]]
            if len(past) < need:
                continue
            best, score = None, -np.inf
            for gi, p in enumerate(G):
                tr = pd.concat([table[(gi, x["id"])] for x in past if len(table[(gi, x["id"])])], ignore_index=True) \
                    if any(len(table[(gi, x["id"])]) for x in past) else pd.DataFrame()
                s = objective(metrics(tr), cfg["min_trades"])
                if s > score:
                    best, score = gi, s
            if best is None:
                continue
            t = table[(best, e["id"])]
            m = metrics(t)
            oos.append(dict(selection=mode, event=e["id"], event_type=e["type"], n_past=len(past),
                            params=json.dumps(G[best]), calib_t=score, **{k: m[k] for k in ("n_trades", "net_usd", "win_rate", "avg_net_usd")}))
            if len(t):
                t.assign(selection=mode).to_csv(out / f"s5_trades_{mode}_{e['id']}.csv", index=False)
    oos = pd.DataFrame(oos); oos.to_csv(out / "s5_rolling_oos.csv", index=False)

    # fixed benchmark rules (no fitting at all)
    bench = {"follow 1m, hold 5": dict(k=1, c=0.0, H1=5, H2=0), "fade after 5m, hold 30": dict(k=5, c=0.0, H1=0, H2=30),
             "follow 5, then fade 20": dict(k=1, c=0.0, H1=5, H2=20)}
    brow = []
    for name, p in bench.items():
        for e in events:
            m = metrics(run_rule(e, p, specs))
            brow.append(dict(rule=name, event=e["id"], event_type=e["type"], **{k: m[k] for k in ("n_trades", "net_usd", "win_rate")}))
    bench_df = pd.DataFrame(brow); bench_df.to_csv(out / "s5_fixed_rules.csv", index=False)

    # reaction paths by event type
    paths = {}
    for typ in ("election", "fomc"):
        P = []
        for e in [x for x in events if x["type"] == typ]:
            df = e["closes"].rename(columns=lambda r: f"{r}XX_close")   # root() drops the 2-char contract month
            p_ = A.reaction_paths(df, e["news"], k=cfg.get("path_k", 3))
            if not p_.empty:
                P.append(p_)
        paths[typ] = pd.concat(P) if P else pd.DataFrame()
    A.plot_paths(paths, out / "s5_reaction_paths_by_type.png", k=cfg.get("path_k", 3))
    ps = pd.concat([A.path_summary(P, k=cfg.get("path_k", 3)).assign(event_type=t) for t, P in paths.items() if not P.empty])
    ps.to_csv(out / "s5_reaction_path_summary.csv", index=False)

    _plots(oos, full, bench_df, out)
    _summary(events, oos, full, bench_df, ps, cfg, out)


def _plots(oos, full, bench, out):
    fig, axes = plt.subplots(1, 2, figsize=(15, 4.5))
    for ax, mode in zip(axes, ("all_past_events", "same_type_past_events")):
        d = oos[oos.selection == mode]
        if d.empty:
            continue
        col = ["tab:red" if t == "election" else "tab:blue" for t in d.event_type]
        ax.bar(range(len(d)), d.net_usd, color=col)
        ax2 = ax.twinx(); ax2.plot(range(len(d)), d.net_usd.cumsum(), color="k", marker=".", lw=1)
        ax2.set_ylabel("cumulative USD")
        ax.set_xticks(range(len(d)), [e.replace("fomc_", "") for e in d.event], rotation=60, fontsize=7)
        ax.axhline(0, color="k", lw=0.6); ax.set_ylabel("out-of-sample net USD per event (6 instruments, 1 lot)")
        ax.set_title(f"S5 rolling test, params from {mode.replace('_', ' ')} (red = election, blue = FOMC)", fontsize=9)
    fig.tight_layout(); fig.savefig(out / "s5_rolling_oos.png", dpi=130); plt.close(fig)

    # which parameter shapes work where: median net USD per event type by (H1, H2)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for ax, typ in zip(axes, ("election", "fomc")):
        d = full[full.event_type == typ].groupby(["H1", "H2"]).net_usd.mean().unstack()
        lim = np.nanmax(np.abs(d.values)) or 1
        im = ax.imshow(d.values, cmap="RdYlGn", vmin=-lim, vmax=lim, aspect="auto")
        ax.set_xticks(range(len(d.columns)), d.columns); ax.set_yticks(range(len(d.index)), d.index)
        ax.set_xlabel("H2: fade minutes"); ax.set_ylabel("H1: follow minutes")
        for i in range(d.shape[0]):
            for j in range(d.shape[1]):
                if np.isfinite(d.values[i, j]):
                    ax.text(j, i, f"{d.values[i, j]:,.0f}", ha="center", va="center", fontsize=7)
        ax.set_title(f"{typ}: mean net USD per event, averaged over k and c", fontsize=9)
        fig.colorbar(im, ax=ax)
    fig.tight_layout(); fig.savefig(out / "s5_shape_heatmap.png", dpi=130); plt.close(fig)


def _summary(events, oos, full, bench, ps, cfg, out):
    def f(d):
        if d is None or not len(d):
            return "(none)"
        d = d.copy()
        for c in d.select_dtypes("number"):
            d[c] = d[c].round(3)
        return d.to_markdown(index=False)
    tot = oos.groupby("selection").agg(events=("event", "size"), trades=("n_trades", "sum"), net_usd=("net_usd", "sum"),
                                       events_positive=("net_usd", lambda s: int((s > 0).sum())))
    bt = bench.groupby(["rule", "event_type"]).agg(events=("event", "size"), trades=("n_trades", "sum"),
                                                   net_usd=("net_usd", "sum"), events_positive=("net_usd", lambda s: int((s > 0).sum())))
    shape = full.groupby(["event_type", "H1", "H2"]).net_usd.mean().unstack().round(0)
    L = ["# S5 follow-then-fade: rolling test across events", "",
         f"Events ({len(events)}): " + ", ".join(f"{e['id']} ({len(e['news'])} news)" for e in events), "",
         "Each event is traded with parameters chosen ONLY on the events before it. P&L per 1 contract of each of "
         f"{', '.join(cfg['instruments'])}; costs >= 1 tick per round trip per leg + ${cfg['fee_usd_round_trip']}.", "",
         "## Out-of-sample totals", "", f(tot.reset_index()), "",
         "## Out-of-sample, event by event", "", f(oos), "",
         "## Fixed rules, no fitting (same rule on every event)", "", f(bt.reset_index()), "",
         "## Which shape works where: mean net USD per event by follow minutes (rows) x fade minutes (columns)", "",
         shape.reset_index().to_markdown(index=False), "",
         "## Reaction paths after news, by event type (signed by the first 3-minute move; extra > 0 = continuation)", "",
         f(ps), "", "Plots: `s5_rolling_oos.png`, `s5_shape_heatmap.png`, `s5_reaction_paths_by_type.png`."]
    (out / "summary.md").write_text("\n".join(L))
