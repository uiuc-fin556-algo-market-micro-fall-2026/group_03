"""Run the event backtest for one config.

    python run.py configs/midterms_2026.yaml               # full run, results in results/<event id>/
    python run.py configs/midterms_2026.yaml --perms 0     # skip the permutation test (fast)
    python run.py configs/midterms_2026.yaml --data-root /path/to/3_fin556
    python run.py configs/elections_multi.yaml              # v2: walk-forward + cross-event, all models
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from ebt.backtest import run_all
from ebt.data import build_panel, load_config
from ebt.eventstudy import lead_lag, lead_lag_plot, pricing_regression, timeline_plot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("config")
    ap.add_argument("--data-root", default=None)
    ap.add_argument("--perms", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--passive", action="store_true",
                    help="book configs: run the passive limit-order simulation instead (results/<id>__passive)")
    ap.add_argument("--fee-profile", default=None,
                    help="strategies / event_rules: none | flat_2.5 | retail_ibkr (see ebt/strat/engine.py)")
    a = ap.parse_args()

    cfg = load_config(a.config, a.data_root)
    eid = cfg["event"]["id"] if "event" in cfg else cfg["id"]
    if a.fee_profile:
        cfg.setdefault("costs", {})["fee_profile"] = a.fee_profile
        cfg["fee_profile"] = a.fee_profile
        eid = f"{eid}__fees_{a.fee_profile}"
    out = Path(a.out or Path(__file__).parent / "results" / eid)
    out.mkdir(parents=True, exist_ok=True)

    if cfg.get("kind") == "event_rules":
        from ebt.strat.event_rules import run_event_rules
        return run_event_rules(cfg, out, a.data_root)

    if cfg.get("kind") == "strategies":
        from ebt.strat.run import run_strategies
        return run_strategies(cfg, out, a.data_root)

    if cfg.get("kind") == "multi":
        from ebt.multi import run_multi
        return run_multi(cfg, out, a.data_root)

    if cfg.get("kind") == "transfer":
        from ebt.strat.transfer import run_transfer
        run_transfer(cfg, out, a.data_root)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "kalshi_fv_maker":
        from ebt.strat.kalshi_fv import run_kalshi_fv_maker
        run_kalshi_fv_maker(cfg, out)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "kalshi_fv_quotes":
        from ebt.strat.kalshi_fv import run_kalshi_fv_quotes
        run_kalshi_fv_quotes(cfg, out)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "kalshi_fv":
        from ebt.strat.kalshi_fv import run_kalshi_fv
        run_kalshi_fv(cfg, out)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "sentinel":
        from ebt.sentinel import run_sentinel
        run_sentinel(cfg, out)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "impact":
        from ebt.impact import run_impact
        run_impact(cfg, out, a.data_root)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "risk":
        from ebt.strat.risk import run_risk
        run_risk(cfg, out, Path(__file__).parent / "results")
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "calibration":
        from ebt.calibration import run_calibration
        run_calibration(cfg, out)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "corr_atlas":
        from ebt.corr_atlas import run_corr_atlas
        run_corr_atlas(cfg, out, a.data_root)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "book" and a.passive:
        from ebt.passive import run_passive
        cfg.setdefault("passive", {})
        for k, v in dict(every_s=5, live_s=10, delta=0.05, markout_s=[1, 10, 60],
                         queue_models=["conservative", "optimistic"],
                         rules=["both", "signal_side", "signal_skip", "both_gated", "signal_side_gated"],
                         fee_ticks_per_side=0.18).items():
            cfg["passive"].setdefault(k, v)
        out = out.parent / f"{eid}__passive"
        run_passive(cfg, out)
        print((out / "summary.md").read_text()); return

    if cfg.get("kind") == "book":
        return run_book(cfg, out)

    panel = build_panel(cfg)
    panel.to_parquet(out / "panel.parquet")
    print(f"panel {panel.shape}, {panel.index[0]} -> {panel.index[-1]}")

    # 1. descriptive event study
    night = cfg["backtest"]["splits"].get("pre_event_to_night", {}).get("test") or [cfg["window"]["start"], cfg["window"]["end"]]
    timeline_plot(panel, cfg, out / "timeline_full.png")
    timeline_plot(panel, cfg, out / "timeline_event_night.png", window=night)
    lead_sig = cfg.get("main_signal", list(cfg["signals"])[0])
    ll = lead_lag(panel, lead_sig, night)
    ll.to_csv(out / f"lead_lag_{lead_sig}.csv")
    lead_lag_plot(ll, lead_sig, out / f"lead_lag_{lead_sig}.png")
    reg = pd.concat([pricing_regression(panel, g, night, step) for g in cfg["signals"] for step in (1, 5, 15)])
    reg.to_csv(out / "pricing_regression.csv", index=False)

    # 2. predictive backtest
    res, extras = run_all(panel, cfg, a.perms)
    res.to_csv(out / "backtest_results.csv", index=False)
    imps = {f"{k[0]}|{k[1]}|{k[2]}": e["importance"] for k, e in extras.items() if "importance" in e}
    if imps:
        pd.DataFrame(imps).to_csv(out / "gbm_feature_importance.csv")
    write_summary(res, reg, ll, lead_sig, cfg, out)
    print((out / "summary.md").read_text())
    print(f"\nresults written to {out}")


def run_book(cfg, out):
    from ebt.backtest_book import run as run_b
    r = run_b(cfg, out)
    res, liq = r["results"], r["liquidity"]
    L = [f"# Order-book backtest summary: {cfg['event']['id']}", "",
         "Model trained on `train` days only, then applied unchanged to a held-out normal day (`control`) "
         "and to the event days (`event`). AUC 0.5 = no information. Only seconds where the mid moved are scored.", ""]
    piv = res.pivot_table(index=["horizon_s", "date", "role"], columns="model", values="auc").round(3)
    L += ["## AUC by day", "", piv.reset_index().to_markdown(index=False), ""]
    hp = res.pivot_table(index=["horizon_s", "date", "role"], columns="model", values="hit_rate").round(3)
    L += ["## Hit rate by day", "", hp.reset_index().to_markdown(index=False), ""]
    pn = res[res.role != "train"].pivot_table(index=["horizon_s", "date", "role"], columns="model",
                                              values="net_ticks").round(0)
    L += ["## Net ticks after 1 tick per round trip (non-overlapping trades)", "",
          pn.reset_index().to_markdown(index=False), ""]
    L += ["## Liquidity: event days vs normal days (per-minute averages)", "",
          liq.round(3).reset_index().to_markdown(index=False), "",
          "Plots: `liquidity.png`, `book_auc_by_tau.png`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    print((out / "summary.md").read_text())


def write_summary(res, reg, ll, lead_sig, cfg, out):
    L = [f"# Backtest summary: {cfg['event']['id']}", ""]
    L += ["## Does adding Kalshi help? (logistic model, test-set AUC)", "",
          "AUC 0.5 = no information. `perm p` = share of 200 shuffled-label refits that beat the real AUC "
          "(small = unlikely to be luck). Labels overlap for horizons > 1 min, so treat p-values as optimistic.", ""]
    piv = res[res.model.str.startswith("logistic")].pivot_table(
        index=["split", "target", "horizon_min"], columns="model", values="auc")
    order = ["logistic, CME only", "logistic, CME + Kalshi", "logistic, CME + Kalshi prob changes only",
             "logistic, CME + Kalshi activity only"]
    piv = piv[[c for c in order if c in piv]]
    piv.columns = [c.replace("logistic, ", "AUC ") for c in piv.columns]
    if "auc_perm_p" in res:
        pp = res[res.model == "logistic, CME + Kalshi"].set_index(["split", "target", "horizon_min"])["auc_perm_p"]
        piv["perm p (CME + Kalshi)"] = pp
    piv["n_test"] = res[res.model == "logistic, CME + Kalshi"].set_index(["split", "target", "horizon_min"])["n_test"]
    L += [piv.round(3).reset_index().to_markdown(index=False), ""]
    L += ["## Average over targets and horizons", "",
          res.groupby(["split", "model"])[["auc", "hit_rate", "net_ticks"]].mean().round(3).reset_index().to_markdown(index=False), ""]
    L += ["## Lead-lag on election night", "",
          f"corr(change in {lead_sig}, CME return L minutes later). L < 0: CME moved first; L > 0: Kalshi moved first.", ""]
    peak = ll.abs().idxmax()
    L += [pd.DataFrame({"peak lag (min)": peak, "corr at peak": [ll.loc[peak[c], c] for c in ll],
                        "corr at L=-1": ll.loc[-1], "corr at L=+1": ll.loc[1]}).round(3).to_markdown(), ""]
    L += ["## Pricing regression (CME return on probability change, election night)", "",
          "beta = bp move for a full 0 -> 1 move in the probability. HAC t-stats.", "",
          reg.round(3).to_markdown(index=False), ""]
    (out / "summary.md").write_text("\n".join(L))


if __name__ == "__main__":
    main()
