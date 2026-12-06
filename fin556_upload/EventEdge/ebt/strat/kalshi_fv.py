"""Strategy 1: trade Kalshi's daily S&P 500 range markets against a fair value from ES futures.

Why: across every event studied, CME futures move first and Kalshi follows 1-10 minutes later, and the calibration
study found cheap Kalshi brackets overpriced. So the futures market is the better forecaster of the S&P close; the
trade is on Kalshi, priced off ES.

Fair value at decision time t for a market on the S&P 500 close at time c (16:00 ET):
  S_hat  = ES(t) - basis, basis = ES at c minus the official close, measured on the PREVIOUS trading day (same
           contract; days right after a roll are skipped)
  sigma  = k x ES 1-minute log-return std over the last `vol_window` minutes x sqrt(minutes to c) x S_hat
  P(close in [L, U]) under a Student-t with `df` degrees of freedom (fat tails); "greater" / "less" markets one-sided.
k is fitted on the training months (minimum log loss of the fair value against outcomes), then frozen.

Trading: at each decision time, for every market that traded in the last `max_age` minutes, the last trade price p
stands in for the market price. Buy YES if fair - p > theta, buy NO if p - fair > theta; hold to settlement
(payoff 1 or 0). Costs: `half_spread` paid on entry plus Kalshi's taker fee 0.07 x P x (1 - P) per contract
(published general fee). At most one position per market. theta is chosen on the training months (t-stat of mean
P&L per contract), then tested on the later months.

Benchmarks on the same test months: (a) fade longshots: buy NO on every bracket priced <= `longshot_max` at
`longshot_tau` before the close; (b) the same fair-value rule using ES `stale_min` minutes earlier, to show how much of
the edge is the ES lead.
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats


def load(root: Path, cfg: dict):
    d = root / cfg["kalshi_folder"]
    m = pd.DataFrame(json.loads((d / "markets.json").read_text()))
    m = m[m.result.isin(["yes", "no"])].copy()
    m["y"] = (m.result == "yes").astype(int)
    m["close"] = pd.to_datetime(m.close_time, utc=True, format="ISO8601")
    st = json.loads((d / "settlement.json").read_text())
    m["settle"] = m.event_ticker.map(lambda e: float(st[e]["expiration_value"]) if e in st and st[e]["expiration_value"]
                                     else np.nan)
    t = pd.read_csv(d / "trades_all.csv", usecols=["ts_utc", "ticker", "yes_price", "size"])
    t["ts"] = pd.to_datetime(t.ts_utc, utc=True, format="ISO8601")
    t = t[t.ticker.isin(m.ticker)].sort_values("ts")
    es = pd.read_parquet(root / cfg["es_file"])[["close", "instrument_id"]].sort_index()
    return m, t, es


def daily_basis(m: pd.DataFrame, es: pd.DataFrame) -> pd.DataFrame:
    ev = m.groupby("event_ticker").agg(close=("close", "first"), settle=("settle", "first")).dropna().sort_values("close")
    # bars are stamped at their start: the close AT time c is the close of the bar that starts at c - 1 min
    pos = es.index.searchsorted(pd.DatetimeIndex(ev.close) - pd.Timedelta(minutes=1), side="right") - 1
    ev["es_close"] = es.close.values[pos]
    ev["inst"] = es.instrument_id.values[pos]
    ev["basis"] = ev.es_close - ev.settle
    ev["basis_prev"] = ev.basis.shift(1)
    ev.loc[ev.inst != ev.inst.shift(1), "basis_prev"] = np.nan     # roll: previous basis is for another contract
    return ev


def fair_prob(S, sig, L, U, kind, df):
    dist = stats.t(df) if df else stats.norm
    if kind == "greater":
        return 1 - dist.cdf((L - S) / sig)
    if kind == "less":
        return dist.cdf((U - S) / sig)
    return dist.cdf((U - S) / sig) - dist.cdf((L - S) / sig)


def snapshots(m, t, es, ev, cfg, es_lag_min=0) -> pd.DataFrame:
    """One row per (market, decision time) with a recent trade: price, fair value, outcome."""
    r = np.log(es.close).diff()
    vol = r.rolling(cfg["vol_window"], min_periods=cfg["vol_window"] // 2).std()
    rows = []
    taus = cfg["decision_minutes_before_close"]
    by_tk = {k: (g.ts.values, g.yes_price.values) for k, g in t.groupby("ticker")}
    for e, g in m.groupby("event_ticker"):
        if e not in ev.index or not np.isfinite(ev.loc[e, "basis_prev"]):
            continue
        c, b = ev.loc[e, "close"], ev.loc[e, "basis_prev"]
        for tau in taus:
            at = c - pd.Timedelta(minutes=tau)
            es_at = at - pd.Timedelta(minutes=es_lag_min)
            # last COMPLETE bar at time `at`: starts at <= at - 1 min (bars are stamped at their start)
            i = es.index.searchsorted(es_at - pd.Timedelta(minutes=1), side="right") - 1
            if i < 0 or (es_at - es.index[i]) > pd.Timedelta(minutes=5):
                continue
            S = es.close.iloc[i] - b
            s1 = vol.iloc[i]
            if not np.isfinite(s1) or s1 <= 0:
                continue
            at64 = np.datetime64(at.tz_convert(None))
            for mk in g.itertuples():
                if mk.ticker not in by_tk:
                    continue
                ts, px = by_tk[mk.ticker]
                j = np.searchsorted(ts, at64, side="right") - 1
                if j < 0 or (at64 - ts[j]) > np.timedelta64(cfg["max_age_min"], "m"):
                    continue
                k_ = np.searchsorted(ts, at64, side="right")          # first trade strictly after `at`
                nxt = px[k_] if k_ < len(ts) and (ts[k_] - at64) <= np.timedelta64(cfg["next_trade_min"], "m") else np.nan
                rows.append(dict(event=e, ticker=mk.ticker, tau=tau, at=at, kind=mk.strike_type,
                                 L=mk.floor_strike, U=mk.cap_strike, y=mk.y, p=px[j], p_next=nxt,
                                 age_min=(at64 - ts[j]) / np.timedelta64(1, "m"), S=S, s1=s1, month=at.month))
    return pd.DataFrame(rows)


def add_fair(snap: pd.DataFrame, k: float, df) -> pd.DataFrame:
    s = snap.copy()
    sig = k * s.s1 * np.sqrt(s.tau) * s.S
    s["fair"] = [fair_prob(S, sg, L, U, kd, df) for S, sg, L, U, kd in zip(s.S, sig, s.L, s.U, s.kind)]
    s["fair"] = s.fair.clip(0.001, 0.999)
    return s


def logloss(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def trades_from(s: pd.DataFrame, theta: float, half_spread: float, fee_rate: float,
                exec_next: bool = False, max_age: float | None = None) -> pd.DataFrame:
    """First signal per market; buy YES if fair - p > theta, buy NO if p - fair > theta; hold to settlement.
    exec_next: fill at the next actual trade after the decision (signals without one are dropped) instead of the
    last trade before it. max_age: only use last trades at most this many minutes old for the signal."""
    s = s.sort_values("at")
    if max_age is not None:
        s = s[s.age_min <= max_age]
    edge = s.fair - s.p
    sig = np.where(edge > theta, 1, np.where(edge < -theta, -1, 0))
    x = s[sig != 0].assign(dir=sig[sig != 0])
    if exec_next:
        x = x[x.p_next.notna()]
    x = x.drop_duplicates("ticker", keep="first")
    fill = x.p_next if exec_next else x.p
    px = np.where(x.dir == 1, fill + half_spread, (1 - fill) + half_spread)     # price paid for YES or for NO
    px = np.clip(px, 0.01, 0.99)
    win = np.where(x.dir == 1, x.y, 1 - x.y)
    fee = fee_rate * px * (1 - px)
    return x.assign(paid=px, fee=fee, pnl=win - px - fee)


def summarise(tr: pd.DataFrame) -> dict:
    if tr.empty:
        return dict(trades=0)
    p = tr.pnl
    day = tr.groupby("event").pnl.sum()
    eq = day.cumsum()
    return dict(trades=len(p), days=len(day), win_rate=(p > 0).mean(), pnl_per_contract=p.mean(),
                total_pnl=p.sum(), t_stat=p.mean() / p.std(ddof=1) * np.sqrt(len(p)) if len(p) > 1 else np.nan,
                daily_sharpe_ann=day.mean() / day.std(ddof=1) * np.sqrt(252) if len(day) > 1 else np.nan,
                max_drawdown=float((eq.cummax() - eq).max()), avg_price_paid=tr.paid.mean(),
                share_buy_no=(tr.dir == -1).mean())


def run_kalshi_fv(cfg: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    root = Path(cfg["_data_root"])
    m, t, es = load(root, cfg)
    ev = daily_basis(m, es)
    train_m, test_m = set(cfg["train_months"]), set(cfg["test_months"])
    snap = snapshots(m, t, es, ev, cfg)
    print(f"{len(snap)} priced snapshots, {snap.event.nunique()} days; basis median {ev.basis.median():.2f}")

    # 1) fit the vol scale k on training months (log loss of fair value vs outcomes)
    tr_s = snap[snap.month.isin(train_m)]
    grid_k = cfg["k_grid"]
    ll = {k: logloss(add_fair(tr_s, k, cfg["df"]).fair.values, tr_s.y.values) for k in grid_k}
    k = min(ll, key=ll.get)
    S = add_fair(snap, k, cfg["df"])
    S["split"] = np.where(S.month.isin(train_m), "train", np.where(S.month.isin(test_m), "test", "other"))
    acc = []
    for sp, g in S.groupby("split"):
        acc.append(dict(split=sp, n=len(g), brier_kalshi=np.mean((g.p - g.y) ** 2), brier_fair=np.mean((g.fair - g.y) ** 2),
                        logloss_kalshi=logloss(g.p.values, g.y.values), logloss_fair=logloss(g.fair.values, g.y.values)))
    ACC = pd.DataFrame(acc)

    # 2) choose theta on training months, test on later months
    hs, fr = cfg["half_spread"], cfg["fee_rate"]
    tun = []
    for th in cfg["theta_grid"]:
        r = summarise(trades_from(S[S.split == "train"], th, hs, fr))
        tun.append(dict(theta=th, **r))
    TUN = pd.DataFrame(tun)
    ok = TUN[TUN.trades >= cfg["min_trades"]]
    theta = float(ok.sort_values("t_stat", ascending=False).theta.iloc[0]) if len(ok) else cfg["theta_grid"][-1]

    res, all_tr = [], {}
    for sp in ("train", "test"):
        tr = trades_from(S[S.split == sp], theta, hs, fr)
        all_tr[("fair_value", sp)] = tr
        res.append(dict(rule="fair value from ES", split=sp, **summarise(tr)))
        for fr2, lab in ((0.0, "no fee"), (cfg["fee_rate_alt"], f"fee x{cfg['fee_rate_alt'] / fr:.1f}")):
            res.append(dict(rule=f"fair value from ES ({lab})", split=sp, **summarise(trades_from(S[S.split == sp], theta, hs, fr2))))
    # robustness: execution at the next real trade; fresher last trades only
    for sp in ("train", "test"):
        res.append(dict(rule="fair value from ES, filled at the NEXT actual trade (within "
                             f"{cfg['next_trade_min']} min)", split=sp,
                        **summarise(trades_from(S[S.split == sp], theta, hs, fr, exec_next=True))))
        for ma in (5, 10):
            res.append(dict(rule=f"fair value from ES, last trade <= {ma} min old", split=sp,
                            **summarise(trades_from(S[S.split == sp], theta, hs, fr, max_age=ma))))
    # benchmark a) fade longshots
    ls = S[(S.tau == cfg["longshot_tau"]) & (S.p <= cfg["longshot_max"])].drop_duplicates("ticker")
    for sp in ("train", "test"):
        x = ls[ls.split == sp].assign(dir=-1)
        px = np.clip((1 - x.p) + hs, 0.01, 0.99)
        x = x.assign(paid=px, fee=fr * px * (1 - px), pnl=(1 - x.y) - px - fr * px * (1 - px))
        res.append(dict(rule=f"fade longshots (p <= {cfg['longshot_max']}, {cfg['longshot_tau']} min before close)",
                        split=sp, **summarise(x)))
    # benchmark b) stale ES
    st = add_fair(snapshots(m, t, es, ev, cfg, es_lag_min=cfg["stale_min"]), k, cfg["df"])
    st["split"] = np.where(st.month.isin(train_m), "train", np.where(st.month.isin(test_m), "test", "other"))
    for sp in ("train", "test"):
        res.append(dict(rule=f"fair value from ES {cfg['stale_min']} min stale", split=sp,
                        **summarise(trades_from(st[st.split == sp], theta, hs, fr))))
    RES = pd.DataFrame(res)

    test_tr = all_tr[("fair_value", "test")]
    by_tau = test_tr.groupby("tau").pnl.agg(["size", "mean", "sum"]).reset_index()
    test_tr["p_bin"] = pd.cut(test_tr.p, [0, 0.05, 0.15, 0.35, 0.65, 0.85, 0.95, 1], include_lowest=True)
    by_p = test_tr.groupby(["p_bin", "dir"], observed=True).pnl.agg(["size", "mean", "sum"]).reset_index()
    S.to_csv(out / "snapshots.csv.gz", index=False)
    pd.concat([v.assign(split=sp) for (_, sp), v in all_tr.items()]).to_csv(out / "trades.csv", index=False)
    for name, df_ in (("results", RES), ("accuracy", ACC), ("tuning", TUN), ("test_by_tau", by_tau)):
        df_.to_csv(out / f"{name}.csv", index=False)

    fig, ax = plt.subplots(1, 2, figsize=(11, 3.8))
    for sp, c in (("train", "C0"), ("test", "C1")):
        tr = all_tr[("fair_value", sp)]
        if len(tr):
            d = tr.groupby("event").pnl.sum()
            d.index = pd.to_datetime([ev.loc[e, "close"] for e in d.index])
            d.sort_index().cumsum().plot(ax=ax[0], color=c, label=sp)
    ax[0].axhline(0, color="k", lw=0.6); ax[0].set_ylabel("cumulative P&L, $ per 1-contract trades")
    ax[0].set_title(f"Fair value from ES: theta {theta}, k {k}", fontsize=9); ax[0].legend(fontsize=8)
    g = S[S.split == "test"]
    bins = np.linspace(0, 1, 11)
    for col, lab, c in (("p", "Kalshi price", "C3"), ("fair", "ES fair value", "C2")):
        b = pd.cut(g[col], bins, include_lowest=True)
        z = g.groupby(b, observed=True).agg(x=(col, "mean"), f=("y", "mean"), n=("y", "size"))
        z = z[z.n >= 20]
        ax[1].plot(z.x, z.f, "o-", color=c, label=lab, ms=4)
    ax[1].plot([0, 1], [0, 1], "k--", lw=0.7); ax[1].set_xlabel("probability"); ax[1].set_ylabel("realised frequency")
    ax[1].set_title("Test months: calibration of Kalshi vs ES fair value", fontsize=9); ax[1].legend(fontsize=8)
    fig.tight_layout(); fig.savefig(out / "kalshi_fv.png", dpi=140); plt.close(fig)

    L = ["# Strategy 1: Kalshi daily S&P 500 ranges vs a fair value from ES futures", "",
         f"Train months {sorted(train_m)}, test months {sorted(test_m)} (2025). Fitted vol scale k = {k}; "
         f"Student-t df = {cfg['df']}; chosen edge threshold theta = {theta}. Costs: half spread {hs} + taker fee "
         f"{fr} x P x (1-P) per contract. P&L in $ per contract (payoff $1). Last trade within {cfg['max_age_min']} min "
         "stands in for the market price (no quote history), so fills are approximate.", "",
         "## Forecast accuracy (all priced snapshots): ES fair value vs Kalshi price", "", ACC.round(4).to_markdown(index=False), "",
         "## Results", "", RES.round(4).to_markdown(index=False), "",
         "## Test months by minutes before close", "", by_tau.round(4).to_markdown(index=False), "",
         "## Test months by entry price and direction (dir 1 = buy YES, -1 = buy NO)", "", by_p.round(4).to_markdown(index=False), "",
         "## Threshold tuning on train months", "", TUN.round(4).to_markdown(index=False), "",
         "Plot: `kalshi_fv.png`. Every trade: `trades.csv`; every priced snapshot: `snapshots.csv.gz`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    return dict(results=RES, accuracy=ACC, k=k, theta=theta)


# --------------------------------------------------------------------------------------------------------------------
# Version 2: executable quotes. Kalshi 1-minute candlesticks give the best YES bid and ask at the end of every minute
# in which the book changed (fetch/fetch_kalshi_quotes.py). The quote in force at decision time t is the last candle
# that ENDS at or before t. Every listed market is priced, traded or not. Buy YES at the ask, buy NO at 1 - bid.
# --------------------------------------------------------------------------------------------------------------------

def load_quotes(root: Path, cfg: dict) -> dict:
    out = {}
    for f in sorted((root / cfg["kalshi_folder"] / "quotes_1m").glob("*.parquet")):
        q = pd.read_parquet(f)
        if q.empty:
            continue
        for tk, g in q.sort_values("ts").groupby("ticker"):
            out[tk] = (pd.DatetimeIndex(g.ts).tz_convert(None).values, g.bid_close.values, g.ask_close.values)
    return out


def snapshots_quotes(m, quotes, es, ev, cfg, es_lag_min=0) -> pd.DataFrame:
    r = np.log(es.close).diff()
    vol = r.rolling(cfg["vol_window"], min_periods=cfg["vol_window"] // 2).std()
    rows = []
    for e, g in m.groupby("event_ticker"):
        if e not in ev.index or not np.isfinite(ev.loc[e, "basis_prev"]):
            continue
        c, b = ev.loc[e, "close"], ev.loc[e, "basis_prev"]
        for tau in cfg["decision_minutes_before_close"]:
            at = c - pd.Timedelta(minutes=tau)
            es_at = at - pd.Timedelta(minutes=es_lag_min)
            i = es.index.searchsorted(es_at - pd.Timedelta(minutes=1), side="right") - 1
            if i < 0 or (es_at - es.index[i]) > pd.Timedelta(minutes=5):
                continue
            S, s1 = es.close.iloc[i] - b, vol.iloc[i]
            if not np.isfinite(s1) or s1 <= 0:
                continue
            at64 = np.datetime64(at.tz_convert(None))
            for mk in g.itertuples():
                if mk.ticker not in quotes:
                    continue
                ts, bid, ask = quotes[mk.ticker]
                j = np.searchsorted(ts, at64, side="right") - 1
                if j < 0:
                    continue
                rows.append(dict(event=e, ticker=mk.ticker, tau=tau, at=at, kind=mk.strike_type, L=mk.floor_strike,
                                 U=mk.cap_strike, y=mk.y, bid=bid[j], ask=ask[j], S=S, s1=s1, month=at.month,
                                 quote_age_min=(at64 - ts[j]) / np.timedelta64(1, "m")))
    s = pd.DataFrame(rows)
    s["mid"] = (s.bid + s.ask) / 2
    s["p"] = s.mid                       # for the accuracy table
    return s


def trades_quotes(s: pd.DataFrame, theta: float, fee_rate: float, max_spread: float | None = None) -> pd.DataFrame:
    """First signal per market at executable prices; hold to settlement. YES: fair - ask > theta (needs an ask < 1);
    NO: bid - fair > theta (needs a bid > 0), paying 1 - bid."""
    s = s.sort_values("at")
    if max_spread is not None:
        s = s[(s.ask - s.bid) <= max_spread]
    buy_yes = (s.ask < 1) & (s.fair - s.ask > theta)
    buy_no = (s.bid > 0) & (s.bid - s.fair > theta)
    d = np.where(buy_yes, 1, np.where(buy_no, -1, 0))
    x = s[d != 0].assign(dir=d[d != 0]).drop_duplicates("ticker", keep="first")
    px = np.where(x.dir == 1, x.ask, 1 - x.bid)
    win = np.where(x.dir == 1, x.y, 1 - x.y)
    fee = fee_rate * px * (1 - px)
    return x.assign(paid=px, fee=fee, pnl=win - px - fee)


def run_kalshi_fv_quotes(cfg: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    root = Path(cfg["_data_root"])
    m, _, es = load(root, cfg)
    quotes = load_quotes(root, cfg)
    ev = daily_basis(m, es)
    train_m, test_m = set(cfg["train_months"]), set(cfg["test_months"])
    snap = snapshots_quotes(m, quotes, es, ev, cfg)
    snap = snap[(snap.ask > snap.bid)]
    print(f"{len(snap)} quoted snapshots, {snap.event.nunique()} days, {snap.ticker.nunique()} markets")

    tr_s = snap[snap.month.isin(train_m)]
    ll = {k: logloss(add_fair(tr_s, k, cfg["df"]).fair.values, tr_s.y.values) for k in cfg["k_grid"]}
    k = min(ll, key=ll.get)
    S = add_fair(snap, k, cfg["df"])
    S["split"] = np.where(S.month.isin(train_m), "train", np.where(S.month.isin(test_m), "test", "other"))
    ACC = pd.DataFrame([dict(split=sp, n=len(g), median_spread=(g.ask - g.bid).median(),
                             brier_mid=np.mean((g.mid - g.y) ** 2), brier_fair=np.mean((g.fair - g.y) ** 2),
                             logloss_mid=logloss(g.mid.values, g.y.values), logloss_fair=logloss(g.fair.values, g.y.values))
                        for sp, g in S.groupby("split")])

    fr = cfg["fee_rate"]
    TUN = pd.DataFrame([dict(theta=th, **summarise(trades_quotes(S[S.split == "train"], th, fr)))
                        for th in cfg["theta_grid"]])
    ok = TUN[TUN.trades >= cfg["min_trades"]]
    theta = float(ok.sort_values("t_stat", ascending=False).theta.iloc[0]) if len(ok) else cfg["theta_grid"][-1]

    res, keep = [], {}
    for sp in ("train", "test"):
        g = S[S.split == sp]
        tr = trades_quotes(g, theta, fr)
        keep[sp] = tr
        res.append(dict(rule="fair value from ES, taker at bid/ask", split=sp, **summarise(tr)))
        res.append(dict(rule="  same, no fee", split=sp, **summarise(trades_quotes(g, theta, 0.0))))
        res.append(dict(rule=f"  same, fee rate {cfg['fee_rate_alt']}", split=sp,
                        **summarise(trades_quotes(g, theta, cfg["fee_rate_alt"]))))
        res.append(dict(rule="  same, spread <= 0.03 only", split=sp, **summarise(trades_quotes(g, theta, fr, 0.03))))
        for th2 in sorted({theta / 2, theta * 2}):
            res.append(dict(rule=f"  same, theta {th2:g}", split=sp, **summarise(trades_quotes(g, th2, fr))))
        # longshot fade at the bid
        ls = g[(g.tau == cfg["longshot_tau"]) & (g.ask <= cfg["longshot_max"]) & (g.bid > 0)].drop_duplicates("ticker")
        px = 1 - ls.bid
        x = ls.assign(dir=-1, paid=px, fee=fr * px * (1 - px), pnl=(1 - ls.y) - px - fr * px * (1 - px))
        res.append(dict(rule=f"fade longshots at the bid (ask <= {cfg['longshot_max']}, {cfg['longshot_tau']} min out)",
                        split=sp, **summarise(x)))
    st = add_fair(snapshots_quotes(m, quotes, es, ev, cfg, es_lag_min=cfg["stale_min"]), k, cfg["df"])
    st["split"] = np.where(st.month.isin(train_m), "train", np.where(st.month.isin(test_m), "test", "other"))
    for sp in ("train", "test"):
        res.append(dict(rule=f"fair value from ES {cfg['stale_min']} min stale", split=sp,
                        **summarise(trades_quotes(st[st.split == sp], theta, fr))))
    RES = pd.DataFrame(res)

    t = keep["test"]
    by_tau = t.groupby("tau").pnl.agg(["size", "mean", "sum"]).reset_index()
    by_dir = t.groupby("dir").pnl.agg(["size", "mean", "sum"]).reset_index()
    # bootstrap by day for the test mean
    rng = np.random.default_rng(0)
    day = t.groupby("event").pnl.agg(["sum", "size"])
    bs = [day.iloc[rng.integers(0, len(day), len(day))].pipe(lambda d: d["sum"].sum() / d["size"].sum())
          for _ in range(2000)] if len(day) else [np.nan]
    ci = np.percentile(bs, [2.5, 97.5])
    pd.concat([v.assign(split=sp) for sp, v in keep.items()]).to_csv(out / "trades.csv", index=False)
    for name, df_ in (("results", RES), ("accuracy", ACC), ("tuning", TUN)):
        df_.to_csv(out / f"{name}.csv", index=False)

    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    for sp, c in (("train", "C0"), ("test", "C1")):
        if len(keep[sp]):
            d = keep[sp].groupby("event").pnl.sum()
            d.index = pd.to_datetime([ev.loc[e, "close"] for e in d.index])
            d.sort_index().cumsum().plot(ax=ax, color=c, label=sp)
    ax.axhline(0, color="k", lw=0.6); ax.set_ylabel("cumulative $ (1 contract per trade)"); ax.legend(fontsize=8)
    ax.set_title(f"Kalshi S&P daily vs ES fair value at real bid/ask (theta {theta}, k {k})", fontsize=9)
    fig.tight_layout(); fig.savefig(out / "kalshi_fv_quotes.png", dpi=140); plt.close(fig)

    L = ["# Strategy 1 v2: Kalshi daily S&P 500 ranges vs ES fair value, at real bid/ask", "",
         f"Quotes: Kalshi 1-minute candlesticks (best YES bid/ask in force at each decision time; every listed market). "
         f"Buy YES at the ask, buy NO at 1 - bid, hold to settlement, 1 contract. Taker fee {fr} x P x (1-P) "
         f"(Kalshi rounds the fee up to the cent per ORDER, so single-contract orders pay more; quoted per contract for "
         f"orders of ~100). Fitted k = {k}, chosen theta = {theta} on train months {sorted(train_m)}; test months "
         f"{sorted(test_m)}.", "",
         "## Forecast accuracy: ES fair value vs Kalshi quote mid", "", ACC.round(4).to_markdown(index=False), "",
         "## Results ($ per contract)", "", RES.round(4).to_markdown(index=False), "",
         f"Test mean P&L per contract, 95% CI from a day-level bootstrap: [{ci[0]:.4f}, {ci[1]:.4f}].", "",
         "## Test months by minutes before close", "", by_tau.round(4).to_markdown(index=False), "",
         "## Test months by direction (1 = buy YES, -1 = buy NO)", "", by_dir.round(4).to_markdown(index=False), "",
         "## Threshold tuning (train)", "", TUN.round(4).to_markdown(index=False), "",
         "Every trade: `trades.csv`. Plot: `kalshi_fv_quotes.png`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    return dict(results=RES, k=k, theta=theta, ci=ci)


# --------------------------------------------------------------------------------------------------------------------
# Version 3: passive (maker) quotes around the ES fair value. Taking the spread costs about as much as the fair value
# is worth, so instead rest a YES bid at min(best bid + 1c, fair - theta) and a YES offer at max(best ask - 1c,
# fair + theta) for `live_min` minutes. Fill rule from the Kalshi trade tape: a trade STRICTLY through our price means
# our order, which had priority, was filled (conservative); a trade AT our price counts in the optimistic variant.
# Adverse selection is in the result: fills happen exactly when the market moves through us. Hold to settlement.
# --------------------------------------------------------------------------------------------------------------------

def maker_trades(s: pd.DataFrame, tape: dict, theta: float, live_min: int, fee_rate: float,
                 optimistic: bool = False) -> pd.DataFrame:
    out = []
    live = np.timedelta64(live_min, "m")
    done = set()
    for r in s.sort_values("at").itertuples():
        if r.ticker in done or r.ticker not in tape:
            continue
        ts, px = tape[r.ticker]
        at64 = np.datetime64(r.at.tz_convert(None))
        a, b = np.searchsorted(ts, at64, side="right"), np.searchsorted(ts, at64 + live, side="right")
        w = px[a:b]
        if not len(w):
            continue
        bid_q = np.floor(min(r.bid + 0.01, r.fair - theta) * 100) / 100
        ask_q = np.ceil(max(r.ask - 0.01, r.fair + theta) * 100) / 100
        hit_b = (w <= bid_q) if optimistic else (w < bid_q)
        hit_a = (w >= ask_q) if optimistic else (w > ask_q)
        ib = np.argmax(hit_b) if bid_q >= 0.01 and hit_b.any() else 10 ** 9
        ia = np.argmax(hit_a) if ask_q <= 0.99 and hit_a.any() else 10 ** 9
        if ib == ia == 10 ** 9:
            continue
        if ib < ia:
            d, paid = 1, bid_q
        else:
            d, paid = -1, 1 - ask_q
        fee = fee_rate * paid * (1 - paid)
        win = r.y if d == 1 else 1 - r.y
        out.append(dict(event=r.event, ticker=r.ticker, tau=r.tau, at=r.at, dir=d, fair=r.fair, bid=r.bid, ask=r.ask,
                        paid=paid, fee=fee, y=r.y, pnl=win - paid - fee))
        done.add(r.ticker)
    return pd.DataFrame(out)


def run_kalshi_fv_maker(cfg: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    root = Path(cfg["_data_root"])
    m, t, es = load(root, cfg)
    quotes = load_quotes(root, cfg)
    ev = daily_basis(m, es)
    train_m, test_m = set(cfg["train_months"]), set(cfg["test_months"])
    snap = snapshots_quotes(m, quotes, es, ev, cfg)
    snap = snap[snap.ask > snap.bid]
    tr_s = snap[snap.month.isin(train_m)]
    ll = {k: logloss(add_fair(tr_s, k, cfg["df"]).fair.values, tr_s.y.values) for k in cfg["k_grid"]}
    k = min(ll, key=ll.get)
    S = add_fair(snap, k, cfg["df"])
    S["split"] = np.where(S.month.isin(train_m), "train", np.where(S.month.isin(test_m), "test", "other"))
    tape = {tk: (pd.DatetimeIndex(g.ts).tz_convert(None).values, g.yes_price.values / (100 if g.yes_price.max() > 1 else 1))
            for tk, g in t.groupby("ticker")}
    mf, lm = cfg["maker_fee_rate"], cfg["live_min"]
    TUN = pd.DataFrame([dict(theta=th, **summarise(maker_trades(S[S.split == "train"], tape, th, lm, mf)))
                        for th in cfg["maker_theta_grid"]])
    ok = TUN[TUN.trades >= cfg["min_trades"]]
    theta = float(ok.sort_values("t_stat", ascending=False).theta.iloc[0]) if len(ok) else cfg["maker_theta_grid"][-1]
    res, keep = [], {}
    for sp in ("train", "test"):
        g = S[S.split == sp]
        tr = maker_trades(g, tape, theta, lm, mf)
        keep[sp] = tr
        res.append(dict(rule=f"maker around ES fair value (theta {theta}, live {lm} min), conservative fills", split=sp,
                        **summarise(tr)))
        res.append(dict(rule="  same, optimistic fills (trade at our price)", split=sp,
                        **summarise(maker_trades(g, tape, theta, lm, mf, optimistic=True))))
        res.append(dict(rule="  same, no maker fee", split=sp, **summarise(maker_trades(g, tape, theta, lm, 0.0))))
        res.append(dict(rule="  same, taker fee rate on fills", split=sp,
                        **summarise(maker_trades(g, tape, theta, lm, cfg["fee_rate"]))))
        # control: the same maker rule with a naive fair value = quote mid (no ES information)
        g0 = g.assign(fair=g.mid)
        res.append(dict(rule="  control: same quotes around the Kalshi MID (no ES)", split=sp,
                        **summarise(maker_trades(g0, tape, theta, lm, mf))))
    RES = pd.DataFrame(res)
    tt = keep["test"]
    rng = np.random.default_rng(0)
    day = tt.groupby("event").pnl.agg(["sum", "size"])
    bs = [day.iloc[rng.integers(0, len(day), len(day))].pipe(lambda d: d["sum"].sum() / d["size"].sum()) for _ in range(2000)]
    ci = np.percentile(bs, [2.5, 97.5])
    pd.concat([v.assign(split=sp) for sp, v in keep.items()]).to_csv(out / "trades.csv", index=False)
    RES.to_csv(out / "results.csv", index=False); TUN.to_csv(out / "tuning.csv", index=False)
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    for sp, c in (("train", "C0"), ("test", "C1")):
        d = keep[sp].groupby("event").pnl.sum()
        d.index = pd.to_datetime([ev.loc[e, "close"] for e in d.index])
        d.sort_index().cumsum().plot(ax=ax, color=c, label=sp)
    ax.axhline(0, color="k", lw=0.6); ax.set_ylabel("cumulative $ (1 contract per fill)"); ax.legend(fontsize=8)
    ax.set_title(f"Kalshi S&P daily: maker quotes around ES fair value (theta {theta})", fontsize=9)
    fig.tight_layout(); fig.savefig(out / "kalshi_fv_maker.png", dpi=140); plt.close(fig)
    L = ["# Strategy 1 v3: maker quotes on Kalshi daily S&P ranges around the ES fair value", "",
         f"At each decision time rest a YES bid at min(bid + 1c, fair - theta) and a YES offer at max(ask - 1c, "
         f"fair + theta) for {lm} minutes; first fill per market, held to settlement, 1 contract. Conservative fill: a "
         f"Kalshi trade strictly through our price. Maker fee {mf} x P x (1-P). k = {k}; theta chosen on train months "
         f"{sorted(train_m)} = {theta}; test months {sorted(test_m)}.", "",
         "## Results ($ per contract)", "", RES.round(4).to_markdown(index=False), "",
         f"Test mean P&L per contract, 95% CI from a day-level bootstrap: [{ci[0]:.4f}, {ci[1]:.4f}].", "",
         "## Tuning (train)", "", TUN.round(4).to_markdown(index=False), "",
         "Every fill: `trades.csv`. Plot: `kalshi_fv_maker.png`.", ""]
    (out / "summary.md").write_text("\n".join(L))
    return dict(results=RES, ci=ci)
