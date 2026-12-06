"""Passive (limit-order) simulation for Backtest B: what is the order-book signal worth to a market maker?

The taker test in backtest_book (cross the spread, pay 1 tick) loses money. A market maker instead posts limit orders
at the best bid / ask, earns the spread when filled, and loses when the price moves against the filled order
(adverse selection). The signal can help by choosing WHICH side to quote.

Every `every_s` seconds, for each quoting rule, a 1-lot limit order joins the BACK of the queue at the best bid
(buy) and / or best ask (sell) and lives `live_s` seconds. Fills are simulated from the per-second book data:
  - queue ahead = displayed size at our price when we join;
  - each second the price is still at our level, seller- (buyer-) initiated volume executes the queue ahead of us
    first; we are filled once that volume exceeds the queue ahead;
  - `optimistic` queue model: cancellations also shorten the queue (queue ahead <= displayed size now);
    `conservative`: only trades move us forward;
  - if the best price moves through our level and volume traded, we are filled (the adverse case);
    if it moves away from us, we wait (the order may still fill if the price comes back before `live_s`).
Each filled order is scored by its markout: mid at fill + h seconds minus our price (buy), or our price minus mid
(sell), in ticks, h in `markout_s`. Markout includes the half spread we earned; a fee per side is subtracted for
the net figure. Orders are scored independently (no inventory), the standard markout analysis.

Quoting rules:
  both          always quote bid and ask (the signal is ignored)
  signal_side   quote only the side the model favours: bid if P(up) > 0.5 + delta, ask if P(up) < 0.5 - delta
  signal_skip   quote both, but drop the side the model is against when |P(up) - 0.5| > delta
The model is the logistic regression on all book features from backtest_book, trained on the `train` days only.
Caveat: one-second snapshots, so the order of trades and quote changes inside a second is not known.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .backtest_book import FEATURES, TICK, available_days, load_day, make_features, make_label
from .models import Logit


def simulate_orders(d: pd.DataFrame, p_up: np.ndarray, every: int, live: int, delta: float,
                    markouts: list[int], queue_model: str, rules: list[str], calm: np.ndarray | None = None) -> pd.DataFrame:
    bid, ask = d.bid_px.values, d.ask_px.values
    bq, aq = d.bid_q1.values, d.ask_q1.values
    sv, bv = d.sell_vol.values, d.buy_vol.values
    mid = (bid + ask) / 2
    n, H = len(d), max(markouts)
    rows = []
    for t in range(0, n - live - H - 1, every):
        if not (np.isfinite(bid[t]) and np.isfinite(ask[t]) and np.isfinite(p_up[t])):
            continue
        sides = {}
        for rule in rules:
            if rule.endswith("_gated"):
                if calm is None or not calm[t]:
                    continue                      # risk switch off: no quotes in abnormal liquidity
                base_rule = rule[:-6]
            else:
                base_rule = rule
            if base_rule == "both":
                s = [1, -1]
            elif base_rule == "signal_side":
                s = [1] if p_up[t] > 0.5 + delta else [-1] if p_up[t] < 0.5 - delta else []
            else:   # signal_skip
                s = [1, -1]
                if p_up[t] > 0.5 + delta:
                    s = [1]
                elif p_up[t] < 0.5 - delta:
                    s = [-1]
            for side in s:
                sides.setdefault(side, []).append(rule)
        for side, rules_here in sides.items():
            price = bid[t] if side == 1 else ask[t]
            ahead = float(bq[t] if side == 1 else aq[t])
            fill = None
            for s_ in range(t + 1, t + live + 1):
                best = bid[s_] if side == 1 else ask[s_]
                vol = sv[s_] if side == 1 else bv[s_]           # aggressors that hit our side
                disp = bq[s_] if side == 1 else aq[s_]
                if not np.isfinite(best):
                    break
                worse_for_us = (best < price) if side == 1 else (best > price)   # level traded / cleared
                away = (best > price) if side == 1 else (best < price)           # market moved away
                if away:
                    continue
                if worse_for_us:
                    if vol > 0:
                        fill = s_; break
                    ahead = 0.0                                  # everyone ahead left; we are first now
                    continue
                # still at our level
                if vol > ahead:
                    fill = s_; break
                ahead -= vol
                if queue_model == "optimistic":
                    ahead = min(ahead, float(disp))
            rec = dict(t=t, side=side, price=price, filled=fill is not None, p_up=p_up[t],
                       spread_ticks=(ask[t] - bid[t]) / TICK)
            if fill is not None:
                rec["fill_s"] = fill - t
                for h in markouts:
                    rec[f"mo_{h}"] = side * (mid[fill + h] - price) / TICK
            for rule in rules_here:
                rows.append(dict(rec, rule=rule))
    return pd.DataFrame(rows)


def run_passive(cfg: dict, out: Path) -> pd.DataFrame:
    out.mkdir(parents=True, exist_ok=True)
    pc = cfg["passive"]
    days = [load_day(cfg, d) for d in available_days(cfg)]
    for d in days:
        d[FEATURES] = make_features(d)[FEATURES]
        d["y"] = make_label(d, 1)
    allp = pd.concat(days)
    ok = allp[FEATURES].replace([np.inf, -np.inf], np.nan).notna().all(axis=1)
    tr = allp[ok & (allp.role == "train") & allp.y.notna() & (allp.y != 0)]
    m = Logit().fit(tr[FEATURES].values, (tr.y > 0).astype(int).values)
    # liquidity risk switch: quote only when L1 depth is not thin AND recent volatility is not high, relative to
    # the training days (thresholds fixed on train days only; both inputs are backward-looking)
    trd = allp[allp.role == "train"]
    gq = pc.get("gate", {"depth_q": 0.25, "vol_q": 0.75})
    depth_thr = trd.logdepth1.quantile(gq["depth_q"])
    vol_thr = trd.rv_60.quantile(gq["vol_q"])
    rows = []
    for d in days:
        calm = ((d.logdepth1 >= depth_thr) & (d.rv_60 <= vol_thr)).fillna(False).values
        X = d[FEATURES].replace([np.inf, -np.inf], np.nan)
        good = X.notna().all(axis=1).values
        p = np.full(len(d), np.nan)
        p[good] = m.predict_proba_up(X[good].values)
        for qm in pc["queue_models"]:
            o = simulate_orders(d, p, pc["every_s"], pc["live_s"], pc["delta"], pc["markout_s"], qm, pc["rules"], calm)
            o["date"], o["role"], o["queue_model"] = d.date.iloc[0], d.role.iloc[0], qm
            o["calm_share"] = calm.mean()
            o["tau_min"] = d.tau_min.values[o.t.values]
            rows.append(o)
    O = pd.concat(rows, ignore_index=True)
    O.to_csv(out / "passive_orders.csv.gz", index=False)

    fee = pc.get("fee_ticks_per_side", 0.18)
    H = pc["markout_s"]
    def agg(g):
        f = g[g.filled]
        r = dict(orders=len(g), fill_rate=g.filled.mean(), fills=len(f), calm_share=g.calm_share.iloc[0])
        for h in H:
            r[f"markout_{h}s"] = f[f"mo_{h}"].mean()
        r[f"net_{max(H)}s_after_fee"] = f[f"mo_{max(H)}"].mean() - fee
        r["net_ticks_total"] = (f[f"mo_{max(H)}"] - fee).sum()
        return pd.Series(r)
    S = (O.groupby(["queue_model", "role", "date", "rule"]).apply(agg, include_groups=False).reset_index())
    S.to_csv(out / "passive_summary.csv", index=False)

    # around the event time: markout of the best rule vs naive, by 10-minute bucket (event days)
    O["bucket"] = (O.tau_min // 10) * 10
    B = (O[O.filled & (O.queue_model == pc["queue_models"][0])]
         .groupby(["role", "rule", "bucket"])[f"mo_{max(H)}"].mean().reset_index())
    B.to_csv(out / "passive_by_tau.csv", index=False)
    fig, ax = plt.subplots(figsize=(10, 3.6))
    for k, (role, rule) in enumerate([(r, u) for r in dict.fromkeys(B.role) for u in ("both", "signal_side")]):
        s = B[(B.role == role) & (B.rule == rule)]
        ax.plot(s.bucket, s[f"mo_{max(H)}"], lw=1.2, ls="-" if rule == "signal_side" else "--",
                color=f"C{list(dict.fromkeys(B.role)).index(role)}", label=f"{role}, {rule}")
    ax.axhline(0, color="k", lw=0.6); ax.axvline(0, color="k", lw=0.6, ls=":")
    ax.set_xlabel("minutes from t0"); ax.set_ylabel(f"mean {max(H)}s markout of fills (ticks)")
    ax.set_title(f"{cfg['event']['id']}: passive fills, {pc['queue_models'][0]} queue (solid = signal side only, "
                 "dashed = quote both)", fontsize=9)
    ax.legend(fontsize=7, ncol=3); fig.tight_layout(); fig.savefig(out / "passive_by_tau.png", dpi=140); plt.close(fig)

    L = [f"# Passive (limit-order) simulation: {cfg['event']['id']}", "",
         f"Every {pc['every_s']} s a 1-lot limit order joins the back of the queue at the best bid and / or ask and "
         f"lives {pc['live_s']} s. Markout = mid h seconds after the fill minus our price (buy; reversed for sell), "
         f"ticks; it includes the half spread earned. Net = {max(H)}s markout - {fee} tick fee per side "
         f"(retail IBKR, ES). Model: logistic, all book features, trained on train days. delta = {pc['delta']}.", "",
         "Rules: `both` quote both sides always; `signal_side` only the side the model favours; `signal_skip` both "
         "sides unless the model leans, then only the favoured side. `*_gated` = the same rule with the liquidity "
         "risk switch: quote only when L1 depth is above the training days' "
         f"{int(100 * gq['depth_q'])}th percentile and 60-s volatility below their {int(100 * gq['vol_q'])}th "
         "percentile (`calm_share` = share of seconds the switch is on).", "",
         S.round(3).to_markdown(index=False), "",
         "Value of the signal to a market maker = markout of `signal_side` minus `both`.", "",
         "Every order: `passive_orders.csv.gz`. By minutes from t0: `passive_by_tau.csv`, `passive_by_tau.png`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    return S
