"""Fetch Kalshi 1-minute candlesticks (best YES bid / ask per minute) for every market in a markets.json.

    python fetch_kalshi_quotes.py <folder with markets.json> [--hours 7] [--budget 160]

Writes <folder>/quotes_1m/<event>.parquet with ts (minute end, UTC), ticker, bid_close, ask_close, bid_low,
ask_high, price_close, volume. Covers the `--hours` before each market's close. Resumable: events already written are
skipped; each run stops after --budget seconds.
"""
import argparse, json, pathlib, time
import pandas as pd, requests

B = "https://api.elections.kalshi.com/trade-api/v2"
S = requests.Session()


def get(path, **q):
    for a in range(6):
        r = S.get(B + path, params=q, timeout=30)
        if r.status_code == 429:
            time.sleep(1 + a); continue
        if r.status_code == 404:
            return {}
        r.raise_for_status(); return r.json()
    return {}


def f(x):
    return float(x) if x not in (None, "") else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder"); ap.add_argument("--hours", type=float, default=7); ap.add_argument("--budget", type=float, default=160)
    a = ap.parse_args()
    d = pathlib.Path(a.folder); out = d / "quotes_1m"; out.mkdir(exist_ok=True)
    m = pd.DataFrame(json.loads((d / "markets.json").read_text()))
    t0 = time.time()
    for ev, g in m.groupby("event_ticker"):
        f_out = out / f"{ev}.parquet"
        if f_out.exists():
            continue
        if time.time() - t0 > a.budget:
            print("budget used; re-run"); return
        rows = []
        for mk in g.itertuples():
            end = int(pd.Timestamp(mk.close_time).timestamp()); st = end - int(a.hours * 3600)
            j = get(f"/historical/markets/{mk.ticker}/candlesticks", start_ts=st, end_ts=end, period_interval=1)
            for c in j.get("candlesticks", []):
                rows.append(dict(ts=c["end_period_ts"], ticker=mk.ticker, bid_close=f(c["yes_bid"]["close"]),
                                 ask_close=f(c["yes_ask"]["close"]), bid_low=f(c["yes_bid"]["low"]),
                                 ask_high=f(c["yes_ask"]["high"]), price_close=f(c["price"]["close"]),
                                 volume=f(c.get("volume"))))
        df = pd.DataFrame(rows)
        if len(df):
            df["ts"] = pd.to_datetime(df.ts, unit="s", utc=True)
        df.to_parquet(f_out)
        print(ev, len(df), flush=True)
    print("done")


if __name__ == "__main__":
    main()
