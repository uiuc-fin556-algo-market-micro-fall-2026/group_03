"""Per-second order-book features for one instrument, built straight from raw CME MDP3 captures.

Input:  the ES-only .slim.zst (or .pcap.zst) files produced by 2_ie421_processing (channel 310).
Decoder: 2_ie421_processing/decoder_py (mdp3.py, readers.py), the same code validated for IE421.
Output: one parquet per day, one row per second (UTC, bar start), columns:

  bid_px, ask_px                 best bid / ask at the end of the second (price units, e.g. 5712.25)
  bid_q1, ask_q1, bid_q5, ...    displayed quantity at level 1, levels 1-5, levels 1-10
  bid_n1, ask_n1                 number of orders at level 1
  ofi                            order-flow imbalance (Cont, Kukanov & Stoikov 2014) summed over the second, contracts
  trade_vol, buy_vol, sell_vol   traded contracts, split by aggressor side
  n_trades                       trade summary entries
  adds, mods, deletes, cancels   order events; cancels = deletes in matching events with no trade
  n_events                       matching events that touched this instrument
The book is CME's own market-by-price top 10 (template 46), rebuilt incrementally. The capture has no snapshot,
so drop a warm-up period at the start of each file set (deeper levels fill in over the first minutes).

    python -m ebt.book_features <out.parquet> <files...> [--security 4916] [--decoder ../../2_ie421_processing]
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

NEW, CHANGE, DELETE, DELETE_THRU, DELETE_FROM, OVERLAY = 0, 1, 2, 3, 4, 5
BID, ASK = "0", "1"
END_OF_EVENT = 0x80
DEPTH = 10
NS = 1_000_000_000


def _import_decoder(decoder_root: Path):
    sys.path.insert(0, str(decoder_root / "decoder_py"))
    from mdp3 import Schema, iter_packet            # noqa: E402
    from readers import channel_endpoints, load_channels, read_any   # noqa: E402
    return Schema, iter_packet, channel_endpoints, load_channels, read_any


class MBP10:
    """Top-10 price levels per side for one security (same logic as 2_ie421_processing/book_py/l3book.py)."""

    def __init__(self):
        self.b = {BID: [None] * DEPTH, ASK: [None] * DEPTH}

    def apply(self, side, level, action, px, qty, n):
        book, i = self.b[side], level - 1
        if not 0 <= i < DEPTH:
            return
        if action == NEW:
            book.insert(i, (px, qty, n)); book.pop()
        elif action in (CHANGE, OVERLAY):
            book[i] = (px, qty, n)
        elif action == DELETE:
            book.pop(i); book.append(None)
        elif action == DELETE_THRU:
            book[:] = [None] * DEPTH
        elif action == DELETE_FROM:
            for j in range(i, DEPTH):
                book[j] = None

    def depth(self, side, k):
        return sum(lv[1] for lv in self.b[side][:k] if lv)


def pick_front_month(files, Schema, iter_packet, read_any, want, schema_path, max_packets=400_000) -> int:
    """Outright with the most traded volume in the first file (spreads have their own SecurityIDs)."""
    sch = Schema(schema_path)
    vol = Counter()
    px = {}
    n = 0
    for ts, ip, port, p in read_any(files[0], want):
        _, _, msgs, _ = iter_packet(p)
        for m in msgs:
            if m[0] == 48:
                for e in sch.decode(p, m)["NoMDEntries"]:
                    vol[e["SecurityID"]] += e["MDEntrySize"] or 0
                    if e.get("MDEntryPx") is not None:
                        px[e["SecurityID"]] = e["MDEntryPx"]
        n += 1
        if n >= max_packets:
            break
    # Calendar spreads have their own SecurityIDs and trade near zero (tens of points vs thousands for an outright).
    # In roll week a spread can out-trade the outrights (2025-03-17), so only securities whose last trade price is
    # at least 20% of the highest price seen qualify.
    def price(sid):
        v = px.get(sid)
        return abs(float(getattr(v, "value", v))) if v is not None else 0.0
    top = max((price(s) for s in vol), default=0.0)
    outright = [sid for sid, _ in vol.most_common() if price(sid) >= 0.2 * top]
    return outright[0] if outright else vol.most_common(1)[0][0]


def build(files: list[str], decoder_root: Path, security: int | None = None) -> tuple[pd.DataFrame, dict]:
    Schema, iter_packet, channel_endpoints, load_channels, read_any = _import_decoder(decoder_root)
    root = decoder_root.parent
    schema_path = root / "0_data_acquisition/schema/templates_FixBinary.xml"
    chmap = load_channels(root / "0_data_acquisition/schema/config.xml")
    want = channel_endpoints(chmap, 310)
    sid = security or pick_front_month(files, Schema, iter_packet, read_any, want, schema_path)
    sch = Schema(schema_path)

    book = MBP10()
    rows = {}                        # second -> dict of state + flows
    flow = defaultdict(Counter)      # second -> counters
    prev_l1 = None                   # (bpx, bq, apx, aq)
    ev_touched = ev_trade = False
    ev_deletes = 0
    ev_ts = 0
    stats = Counter()
    t0 = time.time()
    last_seq, gaps = None, 0

    def close_event():
        nonlocal prev_l1, ev_touched, ev_trade, ev_deletes
        sec = ev_ts // NS
        f = flow[sec]
        f["n_events"] += 1
        if ev_deletes:
            if ev_trade:
                f["fill_deletes"] += ev_deletes
            else:
                f["cancels"] += ev_deletes
        b0, a0 = book.b[BID][0], book.b[ASK][0]
        if b0 and a0:
            l1 = (b0[0], b0[1], a0[0], a0[1])
            if prev_l1 is not None:
                pb, pbq, pa, paq = prev_l1
                bpx, bq, apx, aq = l1
                e = (bq if bpx >= pb else 0) - (pbq if bpx <= pb else 0) \
                    - (aq if apx <= pa else 0) + (paq if apx >= pa else 0)
                f["ofi"] += e
            prev_l1 = l1
            rows[sec] = (b0[0], a0[0], b0[1], a0[1], book.depth(BID, 5), book.depth(ASK, 5),
                         book.depth(BID, 10), book.depth(ASK, 10), b0[2], a0[2])
        ev_touched = ev_trade = False
        ev_deletes = 0

    for path in files:
        for ts, ip, port, p in read_any(path, want):
            seq, _send, msgs, _left = iter_packet(p)
            if last_seq is not None and seq != last_seq + 1:
                gaps += 1
            last_seq = seq
            for m in msgs:
                tid = m[0]
                if tid not in (46, 47, 48):
                    continue
                d = sch.decode(p, m)
                if d is None:
                    continue
                if tid == 46:
                    ents = d["NoMDEntries"]
                    for e in ents:
                        if e["SecurityID"] == sid and e["MDEntryType"] in (BID, ASK):
                            book.apply(e["MDEntryType"], e["MDPriceLevel"], e["MDUpdateAction"],
                                       e["MDEntryPx"], e["MDEntrySize"] or 0, e["NumberOfOrders"] or 0)
                            ev_touched = True
                    for o in d["NoOrderIDEntries"]:
                        ref = o["ReferenceID"]
                        if not ref or ref > len(ents):
                            continue
                        e = ents[ref - 1]
                        if e["SecurityID"] != sid or e["MDEntryType"] not in (BID, ASK):
                            continue
                        _count_order(flow, d["TransactTime"], o["OrderUpdateAction"])
                        if o["OrderUpdateAction"] == DELETE:
                            ev_deletes += 1
                elif tid == 47:
                    for e in d["NoMDEntries"]:
                        if e["SecurityID"] != sid or e["MDEntryType"] not in (BID, ASK):
                            continue
                        _count_order(flow, d["TransactTime"], e["MDUpdateAction"])
                        if e["MDUpdateAction"] == DELETE:
                            ev_deletes += 1
                        ev_touched = True
                else:  # 48 trade summary
                    for e in d["NoMDEntries"]:
                        if e["SecurityID"] != sid:
                            continue
                        f = flow[d["TransactTime"] // NS]
                        q = e["MDEntrySize"] or 0
                        f["trade_vol"] += q
                        f["n_trades"] += 1
                        if e["AggressorSide"] == 1:
                            f["buy_vol"] += q
                        elif e["AggressorSide"] == 2:
                            f["sell_vol"] += q
                        ev_trade = ev_touched = True
                ev_ts = d["TransactTime"]
                if d["MatchEventIndicator"] & END_OF_EVENT and ev_touched:
                    close_event()

    secs = sorted(set(rows) | set(flow))
    grid = np.arange(secs[0], secs[-1] + 1)
    state = pd.DataFrame.from_dict(rows, orient="index",
                                   columns=["bid_px", "ask_px", "bid_q1", "ask_q1", "bid_q5", "ask_q5",
                                            "bid_q10", "ask_q10", "bid_n1", "ask_n1"]).reindex(grid).ffill()
    fl = pd.DataFrame.from_dict({k: dict(v) for k, v in flow.items()}, orient="index").reindex(grid).fillna(0)
    for c in ["ofi", "trade_vol", "buy_vol", "sell_vol", "n_trades", "adds", "mods", "deletes", "cancels",
              "fill_deletes", "n_events"]:
        if c not in fl:
            fl[c] = 0.0
    df = state.join(fl)
    # price scale: mantissa * 1e-9, then fix the display factor so ES lands in the thousands
    scale = 1e-9
    med = np.nanmedian(df["bid_px"]) * scale
    while med > 20000:
        scale /= 10; med /= 10
    df[["bid_px", "ask_px"]] = df[["bid_px", "ask_px"]] * scale
    df.index = pd.to_datetime(grid, unit="s", utc=True)
    df.index.name = "ts"
    info = {"security_id": int(sid), "files": [str(f) for f in files], "sequence_gaps": gaps,
            "seconds": round(time.time() - t0, 1), "rows": len(df)}
    return df, info


def _count_order(flow, transact_ns, action):
    f = flow[transact_ns // NS]
    if action == NEW:
        f["adds"] += 1
    elif action == CHANGE:
        f["mods"] += 1
    elif action == DELETE:
        f["deletes"] += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--security", type=int, default=None)
    ap.add_argument("--decoder", default=str(Path(__file__).resolve().parents[3] / "2_ie421_processing"))
    a = ap.parse_args()
    df, info = build(sorted(a.files), Path(a.decoder), a.security)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(a.out)
    import json
    Path(a.out).with_suffix(".json").write_text(json.dumps(info, indent=1))
    print(info)


if __name__ == "__main__":
    main()
