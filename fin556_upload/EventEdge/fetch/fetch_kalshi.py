"""Fetch every Kalshi trade for a set of events in a UTC window (public API, no key).

    python fetch_kalshi.py <out_dir> <start> <end> EVENT [EVENT ...]
    e.g. python fetch_kalshi.py ../../elections_2024_kalshi 2024-11-01 2024-11-09 PRES-2024 CONTROLS-2024 CONTROLH-2024 POWER-24

Settled, archived markets live under /historical/...; live or recent ones under /markets. Both are tried.
Output: <out_dir>/trades_all.csv (ts_utc, ticker, yes_price, no_price, size, taker_side, is_block_trade, trade_id),
        <out_dir>/markets.json (metadata), <out_dir>/README.md. Re-running skips events already fetched.
"""
import datetime as dt
import json
import pathlib
import sys
import time

import pandas as pd
import requests

BASE = "https://api.elections.kalshi.com/trade-api/v2"
S = requests.Session()


def get(path, **params):
    for attempt in range(8):
        r = S.get(BASE + path, params=params, timeout=30)
        if r.status_code == 429:
            time.sleep(1 + attempt); continue
        if r.status_code == 404:
            return {}
        r.raise_for_status()
        return r.json()
    r.raise_for_status()


def markets(event):
    for ep in ("/markets", "/historical/markets"):
        out, cur = [], None
        while True:
            p = dict(event_ticker=event, limit=200)
            if cur: p["cursor"] = cur
            d = get(ep, **p)
            out += d.get("markets", [])
            cur = d.get("cursor")
            if not cur or not d.get("markets"): break
        if out:
            return out, ep
    return [], None


def trades(ticker, start, end, historical):
    eps = ["/historical/trades", "/markets/trades"] if historical else ["/markets/trades", "/historical/trades"]
    for ep in eps:
        rows, cur = [], None
        while True:
            p = dict(ticker=ticker, limit=1000, min_ts=int(start.timestamp()), max_ts=int(end.timestamp()))
            if cur: p["cursor"] = cur
            d = get(ep, **p)
            rows += d.get("trades", [])
            cur = d.get("cursor")
            if not cur or not d.get("trades"): break
            time.sleep(0.03)
        if rows:
            break
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns={"created_time": "ts_utc", "count_fp": "size",
                            "yes_price_dollars": "yes_price", "no_price_dollars": "no_price"})
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True, format="ISO8601")
    for c in ("size", "yes_price", "no_price"):
        if c in df: df[c] = df[c].astype(float)
    cols = ["ts_utc", "ticker", "yes_price", "no_price", "size", "taker_side", "is_block_trade", "trade_id"]
    return df[[c for c in cols if c in df.columns]]


def main():
    out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    start = dt.datetime.fromisoformat(sys.argv[2]).replace(tzinfo=dt.timezone.utc)
    end = dt.datetime.fromisoformat(sys.argv[3]).replace(tzinfo=dt.timezone.utc)
    events = sys.argv[4:]
    meta_f = out / "markets.json"
    meta = json.loads(meta_f.read_text()) if meta_f.exists() else []
    done = {m["event_ticker"] for m in meta}
    parts = [pd.read_csv(f) for f in sorted(out.glob("trades_ev_*.csv")) if f.stat().st_size > 1]   # skip empty events
    for ev in events:
        if ev in done:
            print(f"{ev}: cached"); continue
        ms, ep = markets(ev)
        evrows = []
        for m in ms:
            tr = trades(m["ticker"], start, end, historical=(ep == "/historical/markets"))
            evrows.append(tr)
            print(f"  {m['ticker']:40s} trades={len(tr):7d} result={m.get('result')}", flush=True)
        df = pd.concat(evrows) if evrows else pd.DataFrame()
        df.to_csv(out / f"trades_ev_{ev}.csv", index=False)
        parts.append(df)
        meta += [{k: m.get(k) for k in ("ticker", "event_ticker", "title", "yes_sub_title", "result",
                                         "close_time", "floor_strike", "cap_strike", "strike_type", "rules_primary")}
                 for m in ms]
        meta_f.write_text(json.dumps(meta, indent=1))
        print(f"{ev}: {len(ms)} markets, {len(df)} trades ({ep})", flush=True)
    allt = pd.concat([p for p in parts if len(p)])
    allt["ts_utc"] = pd.to_datetime(allt["ts_utc"], utc=True, format="ISO8601")
    allt = allt.sort_values("ts_utc")
    allt.to_csv(out / "trades_all.csv", index=False)
    (out / "README.md").write_text(
        f"# Kalshi trades\n\nPulled {dt.date.today()} from the public Kalshi API with `event_backtest/fetch/fetch_kalshi.py`.\n\n"
        f"Window (UTC): {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M}. Events: {', '.join(events)}.\n\n"
        "- `trades_all.csv`: every trade, columns ts_utc, ticker, yes_price, no_price, size (contracts), taker_side, "
        "is_block_trade, trade_id. YES price = market probability of that outcome.\n"
        "- `trades_ev_<event>.csv`: the same, per event.\n- `markets.json`: market metadata and result.\n")
    print("total trades", len(allt))


if __name__ == "__main__":
    main()
