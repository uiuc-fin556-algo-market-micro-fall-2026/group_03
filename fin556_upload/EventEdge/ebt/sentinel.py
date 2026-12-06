"""Order-book "sentinel" (canary) orders in ES: who sits at the front of the queue when a level is hit?

Idea (D. Lariviere): when an aggressive order sweeps a price level, the resting order at the FRONT of the FIFO queue
is filled first, and its owner learns of the fill from a private execution report before the public market-data
feed shows the trade. Some HFT firms are said to keep small orders at the front of ES queues as early-warning
"sentinels", accepting small losses to see price moves first.

What the public MBO feed lets us test (CME MDP3 template 47 = order adds / changes / deletes with OrderID and
priority; template 48 = trade summary listing the aggressor first and then the resting orders filled, in fill
order):
  1. Size of the resting order filled FIRST (rank 1) vs those filled later in the same trade, and vs all orders
     added at that time: are front-of-queue orders unusually often 1-lots?
  2. Age (time resting before the fill) by rank: sentinels are placed early to win queue priority, so rank-1 orders
     should be old relative to later ranks.
  3. Replenishment: after a rank-1 1-lot is filled, how often does a NEW 1-lot order appear on the same side within
     1 / 10 / 100 ms (someone re-posting the sentinel at the next level) vs after rank-1 fills of larger orders.
  4. Sweeps: the same statistics for large aggressors (>= `big_aggr` contracts), which are the trades a sentinel
     is meant to detect.
Order IDs are anonymous, so no owner can be identified: these are footprints, not proof.

Input: tables written by 2_ie421_processing/decoder_py/to_parquet.py (orders, trades, trade_orders) for each
window in the config.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def load_window(d: Path, sid: int | None):
    t = pd.read_parquet(d / "trades.parquet")
    to = pd.read_parquet(d / "trade_orders.parquet")
    if sid is None:
        sid = int(t.groupby("security_id").qty.sum().idxmax())
    # only order ADDS of this security are needed (keeps memory small on busy days)
    o = pd.read_parquet(d / "orders.parquet", columns=["transact_ns", "order_id", "qty", "side", "px", "action"],
                        filters=[("security_id", "==", sid), ("action", "==", 0)])
    # trade summaries that touch only this security, one price level (clean single-level fills)
    key = ["capture_ts_ns", "seq", "msg_i"]
    tg = t.groupby(key).agg(n_sec=("security_id", "nunique"), sec=("security_id", "first"),
                            n_lvl=("px", "nunique"), px=("px", "first"), qty=("qty", "sum"),
                            aggressor=("aggressor", "first"), transact_ns=("transact_ns", "first")).reset_index()
    tg = tg[(tg.n_sec == 1) & (tg.sec == sid) & (tg.n_lvl == 1)]
    to = to.merge(tg[key + ["px", "qty", "aggressor", "transact_ns"]], on=key)
    return o, to, sid


def analyse_window(o: pd.DataFrame, to: pd.DataFrame, label: str, big_aggr: int) -> pd.DataFrame:
    adds = (o[o.action == 0].sort_values("transact_ns").drop_duplicates("order_id")
            [["order_id", "transact_ns", "qty", "side", "px"]]
            .rename(columns={"transact_ns": "add_ns", "qty": "add_qty", "side": "add_side", "px": "add_px"}))
    to = to.copy()
    to["entry_i"] = to.groupby(["capture_ts_ns", "seq", "msg_i"]).cumcount()
    f = to.merge(adds, on="order_id", how="left")
    # aggressor = first entry and not a known resting order; resting fills = known orders after it
    f["resting"] = f.add_ns.notna() & (f.add_ns < f.transact_ns)
    rest = f[f.resting].copy()
    rest["rank"] = rest.groupby(["capture_ts_ns", "seq", "msg_i"]).cumcount() + 1
    rest["n_rest"] = rest.groupby(["capture_ts_ns", "seq", "msg_i"])["rank"].transform("max")
    rest["age_ms"] = (rest.transact_ns - rest.add_ns) / 1e6
    rest["one_lot"] = rest.add_qty == 1
    rest["window"] = label
    rest["big"] = rest.qty >= big_aggr
    return rest


def replenishment(o: pd.DataFrame, rest: pd.DataFrame, lags_ms=(1, 10, 100)) -> pd.DataFrame:
    """After a rank-1 fill, share of cases with a new 1-lot add on the same side within each lag."""
    adds = o[(o.action == 0) & (o.qty == 1)][["transact_ns", "side"]].sort_values("transact_ns")
    out = []
    r1 = rest[rest["rank"] == 1]
    for side in adds.side.unique():
        ts = adds[adds.side == side].transact_ns.values
        sub = r1[r1.add_side == side]
        for lag in lags_ms:
            i0 = np.searchsorted(ts, sub.transact_ns.values, side="right")
            i1 = np.searchsorted(ts, sub.transact_ns.values + int(lag * 1e6), side="right")
            hit = (i1 - i0) > 0
            for one, g in zip([True, False], [sub.one_lot.values, ~sub.one_lot.values]):
                out.append(dict(side=side, lag_ms=lag, rank1_one_lot=one, n=int(g.sum()),
                                share_new_1lot=hit[g].mean() if g.sum() else np.nan))
    R = pd.DataFrame(out)
    return R.groupby(["lag_ms", "rank1_one_lot"]).apply(
        lambda g: pd.Series(dict(n=g.n.sum(), share_new_1lot=np.average(g.share_new_1lot, weights=g.n)
                                 if g.n.sum() else np.nan)), include_groups=False).reset_index()


def run_sentinel(cfg: dict, out: Path) -> pd.DataFrame:
    out.mkdir(parents=True, exist_ok=True)
    root = Path(cfg["_data_root"])
    big = cfg.get("big_aggressor", 10)
    rows, base, rep = [], [], []
    import gc
    for w in cfg["windows"]:
        gc.collect()
        o, to, sid = load_window(root / w["decoded"], w.get("security_id"))
        rest = analyse_window(o, to, w["id"], big)
        rows.append(rest)
        a = o[o.action == 0]
        base.append(dict(window=w["id"], security_id=sid, adds=len(a), share_adds_1lot=(a.qty == 1).mean(),
                         median_add_qty=a.qty.median(), trades=rest[["capture_ts_ns", "seq", "msg_i"]]
                         .drop_duplicates().shape[0], resting_fills=len(rest)))
        rp = replenishment(o, rest).assign(window=w["id"])
        rep.append(rp)
        print(f"[{w['id']}] security {sid}: {len(a)} adds, {len(rest)} resting fills")
        rows[-1] = rest[["window", "rank", "n_rest", "add_qty", "age_ms", "one_lot", "big", "qty", "add_side",
                         "transact_ns"]]
        del o, to
    R, B, P = pd.concat(rows), pd.DataFrame(base), pd.concat(rep)
    R.to_parquet(out / "resting_fills.parquet")

    R["rank_grp"] = pd.cut(R["rank"], [0, 1, 2, 5, 10, 1e9], labels=["1", "2", "3-5", "6-10", "11+"])
    multi = R[R.n_rest >= 3]                                     # trades that filled at least 3 resting orders
    T1 = (multi.groupby(["window", "rank_grp"], observed=True)
          .agg(fills=("one_lot", "size"), share_1lot=("one_lot", "mean"), median_size=("add_qty", "median"),
               median_age_s=("age_ms", lambda v: np.median(v) / 1e3)).reset_index())
    T2 = (multi[multi.big].groupby(["window", "rank_grp"], observed=True)
          .agg(fills=("one_lot", "size"), share_1lot=("one_lot", "mean"),
               median_age_s=("age_ms", lambda v: np.median(v) / 1e3)).reset_index())
    T1.to_csv(out / "by_rank.csv", index=False); T2.to_csv(out / "by_rank_big_sweeps.csv", index=False)
    B.to_csv(out / "baseline.csv", index=False); P.to_csv(out / "replenishment.csv", index=False)

    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8))
    for k, w in enumerate(dict.fromkeys(T1.window)):
        s = T1[T1.window == w]
        axes[0].plot(s.rank_grp.astype(str), s.share_1lot, marker="o", color=f"C{k}", label=w)
        axes[1].plot(s.rank_grp.astype(str), s.median_age_s, marker="o", color=f"C{k}", label=w)
        bl = B[B.window == w].share_adds_1lot.iloc[0]
        axes[0].axhline(bl, color=f"C{k}", lw=0.6, ls=":")
    axes[0].set_xlabel("fill rank in the trade (1 = front of queue)"); axes[0].set_ylabel("share of 1-lot orders")
    axes[0].set_title("Front-of-queue orders: share of 1-lots (dotted = all adds)", fontsize=9)
    axes[1].set_xlabel("fill rank"); axes[1].set_ylabel("median age at fill (s)"); axes[1].set_yscale("log")
    axes[1].set_title("How long the filled order had been resting", fontsize=9)
    axes[0].legend(fontsize=7); fig.tight_layout(); fig.savefig(out / "sentinel_rank.png", dpi=140); plt.close(fig)

    L = ["# Sentinel orders at the front of the ES queue", "",
         "Trades that filled >= 3 resting orders at one price. Rank 1 = the resting order filled first (front of the "
         "FIFO queue). `share_1lot` = share of those orders that were 1 contract when added; compare with the share "
         f"of 1-lots among all adds (`baseline`). Big sweeps: aggressor >= {big} contracts. Order IDs are anonymous: "
         "this is a footprint test, not proof of who did what.", "",
         "## Baseline", "", B.round(3).to_markdown(index=False), "",
         "## By fill rank", "", T1.round(3).to_markdown(index=False), "",
         f"## By fill rank, big sweeps only (aggressor >= {big})", "", T2.round(3).to_markdown(index=False), "",
         "## Replenishment: new 1-lot on the same side within a lag after a rank-1 fill", "",
         P.round(3).to_markdown(index=False), "",
         "Plot: `sentinel_rank.png`. Every resting fill: `resting_fills.parquet`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    return T1
