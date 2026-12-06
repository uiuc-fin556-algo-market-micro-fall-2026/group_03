"""Event impact: how big is the jump at a news time, how long until prices settle, and how much reverses.

News times per event = the event's scheduled markers + prediction-market jumps (|change of the main probability over
3 minutes| >= `jump`, at least `min_gap` minutes apart). Around each news time t0, for the main Kalshi probability
and for each futures contract, on 1-minute data:

  move(h)       change from t0 - 1 min to t0 + h (probability points for Kalshi, bp for futures); also in sigma units
                (futures: 60-minute realised vol before t0, scaled by sqrt(h)).
  final         move at H (default 60 minutes): the "new level".
  peak          the largest move in the direction of the final move within [0, H].
  settle_min    first minute after which the price stays within `band` x |final| of the final level until H.
  half_min      first minute at which the move reaches half of the final move (speed of price discovery).
  given_back    (peak - final) / peak: share of the peak move that reversed by H.
  cont_5_60     move(60) / move(5): > 1 kept going, between 0 and 1 partly reversed, < 0 fully reversed.
Kalshi and futures are measured on the same news times, so half_min shows which market priced the news first.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import yaml

from .corr_atlas import _ts, event_config
from .data import build_panel
from .features import instruments, root
from .strat.strategies import news_times


def path_stats(x: pd.Series, i0: int, H: int, band: float, scale: float, floor: float, pre: int = 1) -> dict:
    """x = price-like series (prob points or log price in bp), i0 = position of the news bar.

    The base is the level `pre` bars before i0 (1 for scheduled news; the start of the detection window for
    jump-detected news, so the move that triggered the detection is counted). The final level is the mean of the
    last 10 minutes (less noisy than one bar). Settled = within max(band x |final|, floor) of the final level."""
    if i0 < pre or i0 + H >= len(x):
        return {}
    base = x.iloc[i0 - pre]
    seg = (x.iloc[i0:i0 + H + 1] - base).values            # moves at h = 0..H
    if np.isnan(base) or np.isnan(seg).mean() > 0.2:
        return {}
    seg = pd.Series(seg).ffill().values
    final = float(np.nanmean(seg[-10:]))
    out = dict(move_1=seg[1], move_5=seg[5], move_15=seg[15], final=final,
               move_5_sig=seg[5] / (scale * np.sqrt(5)) if scale else np.nan,
               final_sig=final / (scale * np.sqrt(H)) if scale else np.nan)
    if abs(final) < 1e-12:
        return {**out, "settle_min": np.nan, "half_min": np.nan, "given_back": np.nan, "cont_5_60": np.nan}
    s = np.sign(final)
    peak = (s * seg).max()
    out["peak"] = s * peak
    out["given_back"] = (peak - s * final) / peak if peak > 0 else np.nan
    out["cont_5_60"] = final / seg[5] if abs(seg[5]) > 1e-12 else np.nan
    reach = np.flatnonzero(s * seg >= 0.5 * abs(final))
    out["half_min"] = int(reach[0]) if len(reach) else np.nan
    inside = np.abs(seg - final) <= max(band * abs(final), floor)
    out_idx = np.flatnonzero(~inside)
    out["settle_min"] = int(out_idx[-1] + 1) if len(out_idx) else 0
    return out


def run_impact(cfg: dict, out: Path, data_root=None) -> pd.DataFrame:
    out.mkdir(parents=True, exist_ok=True)
    here = Path(cfg["_config_path"]).parent.parent
    atlas = yaml.safe_load(open(here / cfg["atlas_config"]))
    atlas["_data_root"], atlas["_config_path"] = cfg["_data_root"], str(here / cfg["atlas_config"])
    H, band, jump = cfg.get("horizon_min", 60), cfg.get("settle_band", 0.2), cfg.get("jump", 0.05)
    want = cfg.get("instruments", ["ES", "ZN"])
    rows, paths = [], []
    for ev in atlas["events"]:
        ecfg = event_config(ev, atlas, here, data_root)
        eid = ecfg["event"]["id"]
        P = build_panel(ecfg)
        main = ecfg["main_signal"]
        p = P[f"{main}_p"]
        a, b = ev["regimes"]["event"]
        mask = (P.index >= _ts(a)) & (P.index < _ts(b))
        markers = [m for m in ecfg["event"].get("markers", {}).values()]
        news = news_times(p, markers, jump, mask=mask, min_gap=cfg.get("min_gap", 30))
        series = {"Kalshi": p * 100}                        # probability points
        for sym in instruments(P):
            if root(sym) in want:
                series[root(sym)] = np.log(P[f"{sym}_close"]) * 1e4      # bp
        for t0 in news:
            i0 = P.index.get_loc(t0)
            is_marker = any(abs(_ts(m) - t0) < pd.Timedelta(minutes=1) for m in markers)
            pre = 1 if is_marker else 4                   # jump news: count from the start of the 3-min window
            for name, x in series.items():
                d1 = x.diff()
                scale = d1.iloc[max(0, i0 - 60):i0].std() if name != "Kalshi" else np.nan
                floor = 2 * scale if name != "Kalshi" else 1.0            # 2 one-minute sigmas / 1 prob point
                st = path_stats(x, i0, H, band, scale, floor if np.isfinite(floor) else 0.0, pre)
                if st:
                    rows.append(dict(event=eid, news_time=t0, source="marker" if is_marker else "kalshi_jump",
                                     series=name, **st))
                    base = x.iloc[i0 - pre]
                    seg = (x.iloc[i0:i0 + H + 1] - base).values
                    paths.append(dict(event=eid, news_time=t0, series=name, path=seg))
        print(f"[{eid}] {len(news)} news times")
    D = pd.DataFrame(rows)
    D.to_csv(out / "impact_by_news.csv", index=False)

    agg = (D.groupby(["event", "series"])
           .agg(news=("final", "size"), abs_move_5=("move_5", lambda v: np.nanmedian(np.abs(v))),
                abs_final=("final", lambda v: np.nanmedian(np.abs(v))),
                half_min=("half_min", "median"), settle_min=("settle_min", "median"),
                given_back=("given_back", "median"), cont_5_60=("cont_5_60", "median"))
           .reset_index())
    agg.to_csv(out / "impact_summary.csv", index=False)

    # who prices first: per news time, Kalshi half-time minus futures half-time
    piv = D[D.source == "marker"].pivot_table(index=["event", "news_time"], columns="series", values="half_min")
    lead = []
    for ins in [c for c in piv.columns if c != "Kalshi"]:
        d = (piv["Kalshi"] - piv[ins]).dropna()
        lead.append(dict(instrument=ins, news=len(d), median_kalshi_minus_futures_min=d.median(),
                         share_futures_first=(d > 0).mean(), share_same_minute=(d == 0).mean()))
    Lead = pd.DataFrame(lead)
    Lead.to_csv(out / "who_moves_first.csv", index=False)

    _plot(paths, D, H, out)
    L = ["# Event impact", "",
         f"News times = scheduled markers + Kalshi jumps (|3-min change| >= {jump:.2f}), inside each event regime, "
         f"at least {cfg.get('min_gap', 30)} minutes apart. Moves from the minute before the news; Kalshi in "
         f"probability points, futures in bp (for jump-detected news, from the start of the 3-minute detection window). "
         f"Final = mean move over minutes {H - 9}-{H}. settle = first minute after which the price stays within "
         f"max({int(band * 100)}% of the final move, 2 one-minute sigmas; 1 point for Kalshi) of it; half = first "
         "minute reaching half of the final move; given back = "
         "share of the peak move that reversed by the end; cont 5->60 = final / 5-min move. Medians across news times.",
         "", agg.round(2).to_markdown(index=False), "",
         "## Who prices the news first (scheduled news only; half-time, Kalshi minus futures, minutes; > 0 = futures first)",
         "", "Jump-detected news times are left out here: they are picked by a Kalshi move, so Kalshi would look first "
         "by construction.", "",
         Lead.round(2).to_markdown(index=False), "",
         "Every news time: `impact_by_news.csv`. Plot: `impact_paths.png` (median absolute path, normalised to the "
         "final move).", ""]
    (out / "summary.md").write_text("\n".join(L))
    return D


def _plot(paths, D, H, out):
    evs = list(dict.fromkeys(D.event))
    fig, axes = plt.subplots(1, len(evs), figsize=(4.2 * len(evs), 3.4), squeeze=False, sharey=True)
    for ax, e in zip(axes[0], evs):
        for k, s in enumerate(dict.fromkeys(D.series)):
            ps = [r["path"] for r in paths if r["event"] == e and r["series"] == s]
            norm = []
            for pth in ps:
                f = pth[-1]
                if abs(f) > 1e-9 and not np.isnan(pth).all():
                    norm.append(pd.Series(pth).ffill().values / f)
            if norm:
                ax.plot(np.arange(H + 1), np.nanmedian(np.vstack(norm), axis=0), lw=1.3, color=f"C{k}",
                        label=f"{s} (n={len(norm)})")
        ax.axhline(1, color="k", lw=0.6, ls="--"); ax.axhline(0, color="k", lw=0.6)
        ax.set_title(e, fontsize=9); ax.set_xlabel("minutes after news"); ax.set_ylim(-0.5, 1.8)
        ax.legend(fontsize=7)
    axes[0, 0].set_ylabel("move / final move (median)")
    fig.suptitle("Price path after news, normalised so the 60-minute move = 1 (> 1 = overshoot, then reversal)",
                 fontsize=9)
    fig.tight_layout(); fig.savefig(out / "impact_paths.png", dpi=140); plt.close(fig)
