"""Risk evaluation of the rules that made money out of sample (S4 news reaction, S5 follow-then-fade).

Reads the trade lists written by the strategy runs (one folder per fee profile) and reports, per strategy and
fee profile, on ONE contract per trade:
  - P&L: net, gross (before fees), fees, trades, win rate, mean / median per trade, t-stat, profit factor
  - concentration: best and worst trade, share of net P&L from the top 3 trades, net P&L without the top 3
  - path: equity curve by exit time, maximum drawdown
  - exposure: maximum number of positions open at once and peak gross notional (price x point value summed over
    open positions); return on peak notional = net / peak notional. Margin is broker-specific and not assumed.
  - by instrument and (S5) by event
Annualised Sharpe is not reported: these are single events of a few hours, so there is no meaningful year to scale
to; the per-trade Sharpe (mean / std of trade P&L) is reported instead.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .engine import SPECS


def _load(path: Path, instrument_default: str | None = None) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    t = pd.read_csv(path)
    if t.empty:
        return t
    for c in ("entry_time", "exit_time"):
        t[c] = pd.to_datetime(t[c], utc=True, format="ISO8601")
    if "instrument" not in t and instrument_default:
        t["instrument"] = instrument_default
    return t.sort_values("exit_time").reset_index(drop=True)


def max_concurrent(t: pd.DataFrame) -> tuple[int, float]:
    """Max number of open positions and peak gross notional (USD) over time."""
    ev = []
    for _, r in t.iterrows():
        pv = SPECS[r.instrument].point_value
        notional = abs(r["size"]) * r.entry_px * pv
        ev += [(r.entry_time, 1, notional), (r.exit_time, -1, -notional)]
    ev.sort(key=lambda x: (x[0], x[1]))            # exits before entries at the same timestamp
    n = peak_n = 0
    g = peak_g = 0.0
    for _, dn, dg in ev:
        n += dn; g += dg
        peak_n, peak_g = max(peak_n, n), max(peak_g, g)
    return peak_n, peak_g


def risk_metrics(t: pd.DataFrame, fee_rt: dict) -> dict:
    if t.empty:
        return dict(n_trades=0)
    p = t.net_usd.values
    fees = np.array([fee_rt[i] * s for i, s in zip(t.instrument, t["size"])])
    cum = np.cumsum(p)
    dd = float((np.maximum.accumulate(np.r_[0, cum])[1:] - cum).max())
    sd = p.std(ddof=1) if len(p) > 1 else np.nan
    srt = np.sort(p)[::-1]
    top3 = srt[:3].sum()
    peak_n, peak_g = max_concurrent(t)
    pos, neg = p[p > 0].sum(), -p[p < 0].sum()
    return dict(n_trades=len(p), net_usd=p.sum(), gross_usd=p.sum() + fees.sum(), fees_usd=fees.sum(),
                win_rate=(p > 0).mean(), mean_usd=p.mean(), median_usd=float(np.median(p)),
                t_stat=p.mean() / sd * np.sqrt(len(p)) if sd and sd > 0 else np.nan,
                sharpe_per_trade=p.mean() / sd if sd and sd > 0 else np.nan,
                profit_factor=pos / neg if neg > 0 else np.inf,
                best_usd=srt[0], worst_usd=srt[-1], top3_share=top3 / p.sum() if p.sum() != 0 else np.nan,
                net_without_top3=p.sum() - top3, max_drawdown_usd=dd,
                max_open_positions=peak_n, peak_notional_usd=peak_g,
                return_on_peak_notional_pct=100 * p.sum() / peak_g if peak_g > 0 else np.nan)


def run_risk(cfg: dict, out: Path, results_root: Path) -> pd.DataFrame:
    from .engine import specs_for
    out.mkdir(parents=True, exist_ok=True)
    rows, by_inst, by_event, curves = [], [], [], {}
    for prof in cfg["fee_profiles"]:
        fee_rt = {r: s.fee for r, s in specs_for(prof).items()}
        for st in cfg["strategies"]:
            folder = results_root / st["folder"].format(profile=prof)
            paths = [q for f in st["files"] for q in sorted(folder.glob(f))]
            t = pd.concat([_load(q) for q in paths] or [pd.DataFrame()], ignore_index=True)
            if t.empty:
                print(f"  missing trades for {st['id']} / {prof} in {folder}"); continue
            t = t.sort_values("exit_time").reset_index(drop=True)
            m = risk_metrics(t, fee_rt)
            rows.append(dict(strategy=st["id"], fee_profile=prof, **m))
            for ins, g in t.groupby("instrument"):
                by_inst.append(dict(strategy=st["id"], fee_profile=prof, instrument=ins, n=len(g),
                                    net_usd=g.net_usd.sum(), win_rate=(g.net_usd > 0).mean()))
            if "event" in t:
                for e, g in t.groupby("event"):
                    by_event.append(dict(strategy=st["id"], fee_profile=prof, event=e, n=len(g),
                                         net_usd=g.net_usd.sum(), worst_usd=g.net_usd.min()))
            curves[(st["id"], prof)] = t[["exit_time", "net_usd"]].assign(cum=t.net_usd.cumsum())
    R, I, E = pd.DataFrame(rows), pd.DataFrame(by_inst), pd.DataFrame(by_event)
    R.to_csv(out / "risk_summary.csv", index=False); I.to_csv(out / "risk_by_instrument.csv", index=False)
    E.to_csv(out / "risk_by_event.csv", index=False)

    strats = list(dict.fromkeys(R.strategy))
    fig, axes = plt.subplots(len(strats), 1, figsize=(11, 3.2 * len(strats)), squeeze=False)
    for ax, sname in zip(axes[:, 0], strats):
        for k, prof in enumerate(cfg["fee_profiles"]):
            c = curves.get((sname, prof))
            if c is not None:
                ax.step(np.arange(len(c)), c.cum, where="post", lw=1.2, color=f"C{k}", label=prof)
        ax.axhline(0, color="k", lw=0.6)
        ax.set_title(f"{sname}: cumulative net USD by trade (1 contract per trade)", fontsize=9)
        ax.set_xlabel("trade number (ordered by exit time)"); ax.set_ylabel("USD"); ax.legend(fontsize=8)
    fig.tight_layout(); fig.savefig(out / "equity_curves.png", dpi=140); plt.close(fig)

    L = ["# Risk of S4 and S5 (out of sample), by fee profile", "",
         "One contract per trade. Fee profiles (per contract, per side): `flat_2.5` = $1.25 everywhere (the original "
         "assumption); `none`; `retail_ibkr` = IBKR $0.85 + CME/CBOT non-member exchange fee + NFA $0.02 "
         "(ES/NQ/RTY $2.25, ZN $1.67, ZB $1.74, ZT $1.52). Spread cost (>= 1 tick per round trip) is in every profile.",
         "Return on peak notional = net P&L / largest gross notional held at one time (margin is broker-specific "
         "and not assumed). Annualised Sharpe is not meaningful for single events of a few hours; "
         "`sharpe_per_trade` = mean / std of trade P&L.", "",
         R.round(3).to_markdown(index=False), "",
         "## By instrument", "", I.round(2).to_markdown(index=False), ""]
    if not E.empty:
        L += ["## By event (S5)", "", E.round(2).to_markdown(index=False), ""]
    L += ["Plot: `equity_curves.png`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    return R
