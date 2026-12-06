"""Strategy 3: do the election news rules (S4, S5) transfer to other kinds of political / macro news?

The rules were chosen on the 2024 election night and made money on the 2026 night (one out-of-sample event). Here
the SAME frozen parameters are applied, with no refitting, to the news times of the 2025 episodes in the
correlation atlas (tariffs, Iran) and, as a check, to both election nights. News times = scheduled markers + Kalshi
jumps (>= `jump` in 3 minutes) inside each event's `event` regime, as in the impact study.

  S4 news reaction : after news, watch k minutes; if the move beats c sigma, follow it for H minutes
  S5 follow-then-fade : follow H1 minutes, then fade H2 minutes
Futures with contract specs: ES NQ RTY ZN ZB ZT. Costs: 1 tick spread + the chosen fee profile.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from ..corr_atlas import _ts, event_config
from ..data import build_panel
from ..features import instruments, root
from .engine import specs_for
from .event_rules import follow_then_fade
from .strategies import news_reaction, news_times


def run_transfer(cfg: dict, out: Path, data_root=None) -> pd.DataFrame:
    out.mkdir(parents=True, exist_ok=True)
    here = Path(cfg["_config_path"]).parent.parent
    atlas = yaml.safe_load(open(here / cfg["atlas_config"]))
    atlas["_data_root"], atlas["_config_path"] = cfg["_data_root"], str(here / cfg["atlas_config"])
    specs = specs_for(cfg.get("fee_profile", "retail_ibkr"))
    s4, s5 = cfg["s4_params"], cfg["s5_params"]
    rows = []
    for ev in atlas["events"]:
        ecfg = event_config(ev, atlas, here, data_root)
        eid = ecfg["event"]["id"]
        P = build_panel(ecfg)
        a, b = ev["regimes"]["event"]
        mask = (P.index >= _ts(a)) & (P.index < _ts(b))
        p = P[f"{ecfg['main_signal']}_p"]
        news = news_times(p, list(ecfg["event"].get("markers", {}).values()), cfg["jump"], mask=mask,
                          min_gap=cfg.get("min_gap", 10))
        for sym in instruments(P):
            r = root(sym)
            if r not in specs:
                continue
            close = P[f"{sym}_close"]
            t4 = news_reaction(close, specs[r], news, s4["k"], s4["c"], s4["H"], s4["mode"])
            if len(t4):
                rows.append(t4.assign(rule="S4 news reaction", event=eid, instrument=r))
            t5 = follow_then_fade(close, specs[r], news, s5["k"], s5["c"], s5["H1"], s5["H2"])
            if len(t5):
                rows.append(t5.assign(rule="S5 follow-then-fade", event=eid, instrument=r))
        print(f"[{eid}] {len(news)} news times")
    T = pd.concat(rows, ignore_index=True)
    T.to_csv(out / "transfer_trades.csv", index=False)

    def agg(g):
        p = g.net_usd
        return pd.Series(dict(trades=len(p), net_usd=p.sum(), win_rate=(p > 0).mean(), mean_usd=p.mean(),
                              t_stat=p.mean() / p.std(ddof=1) * np.sqrt(len(p)) if len(p) > 1 and p.std() > 0 else np.nan,
                              worst_usd=p.min()))
    S = T.groupby(["rule", "event"]).apply(agg, include_groups=False).reset_index()
    I = T.groupby(["rule", "event", "instrument"]).net_usd.sum().unstack().round(0).reset_index()
    S.to_csv(out / "transfer_summary.csv", index=False)
    L = ["# Strategy 3: do the election news rules transfer to other news?", "",
         f"Frozen parameters chosen on the 2024 election: S4 {s4}; S5 {s5}. No refitting. Fee profile "
         f"`{cfg.get('fee_profile', 'retail_ibkr')}`, 1 contract per trade. The 2024 election row is in-sample.", "",
         S.round(2).to_markdown(index=False), "", "## Net USD by instrument", "", I.to_markdown(index=False), "",
         "Every trade: `transfer_trades.csv`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    return S
