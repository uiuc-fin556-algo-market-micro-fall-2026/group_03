"""Market-move detector (phase-3.md §3a). Plain code, no state between steps.

At step time ``t`` (the end of the step ``(prev, t]``), with ``W = window``, ``D = debounce`` and
``p(x)`` = the probability from the latest quote at or before ``x`` on the driver's venue of
record (mid, or ``last`` when a side is missing; the phase-2 ASSUMPTION for open question
§16.1), a ``market_move`` is emitted when all of these hold:

(a) **moved:** ``|p(t-D) - p(t-D-W)| >= min_move_pts`` (in probability points, 0-100);
(b) **persisted:** ``|p(t) - p(t-D-W)| >= min_move_pts``, in the same direction, so a spike that
    reverses inside the debounce window is dropped;
(c) **liquid:** quote volume on that venue over ``(t-D-W, t]`` is at least ``liquidity_floor``
    (design §14, thin liquidity);
(d) **not an unwinding:** the base price ``p(t-D-W)`` was not itself an unconfirmed move of at
    least ``min_move_pts`` in the opposite direction over the window before it. Without (d), the
    fall back after a dropped spike would look like a fresh move.

The base price must exist and be at most ``BASE_LOOKBACK`` old. A driver whose venue of record
has published its resolution gets no more moves. Because the rule needs no memory, a replay is
deterministic and resuming from a checkpoint needs no detector state.
See docs/decisions.md "Event sources and detector".
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

import pandas as pd

from harness.core.models import Event, TriggerRules
from harness.data.interfaces import DataSource
from harness.runtime.sources import DriverRef, _step, iso, stamp

BASE_LOOKBACK = timedelta(hours=24)  # ASSUMPTION: an older last price is no base for a move
_EPS = 1e-9


def _prob(row: pd.Series) -> float | None:
    bid, ask, last = row["bid"], row["ask"], row["last"]
    if pd.notna(bid) and pd.notna(ask):
        return float((bid + ask) / 2.0)
    if pd.notna(last):
        return float(last)
    return None


class MarketMoveDetector:
    def __init__(self, data: DataSource, drivers: Sequence[DriverRef], rules: TriggerRules) -> None:
        self._data = data
        self._drivers = list(drivers)
        self._rules = rules

    def poll(self, prev: datetime, now: datetime) -> list[Event]:
        prev, now = _step(prev, now)
        resolved = {
            (c.contract_id, c.venue)
            for c in self._data.markets.list_contracts(as_of=now)
            if c.resolved_at is not None
        }
        out = []
        for d in self._drivers:
            if (d.contract_id, d.venue) in resolved:
                continue
            event = self._check(d, now)
            if event is not None:
                out.append(event)
        return out

    def _check(self, d: DriverRef, t: datetime) -> Event | None:
        r = self._rules
        w, db = r.window, r.debounce
        base_t = t - db - w
        earliest = base_t - w - BASE_LOOKBACK
        hist = self._data.markets.get_history(d.contract_id, earliest, as_of=t, venue=d.venue)
        if hist.empty:
            return None
        hist = hist.sort_values("ts", kind="mergesort").reset_index(drop=True)

        def at(x: datetime, *, max_age: timedelta | None = None) -> tuple[float, pd.Series] | None:
            rows = hist[hist["ts"] <= x]
            if rows.empty:
                return None
            row = rows.iloc[-1]
            if max_age is not None and x - row["ts"].to_pydatetime() > max_age:
                return None
            p = _prob(row)
            return None if p is None else (p, row)

        base = at(base_t, max_age=BASE_LOOKBACK)
        detected = at(t - db)
        current = at(t)
        if base is None or detected is None or current is None:
            return None
        p0, p1, p2 = base[0], detected[0], current[0]
        thr = r.min_move_pts / 100.0
        moved = abs(p1 - p0) + _EPS >= thr
        persisted = abs(p2 - p0) + _EPS >= thr and (p2 - p0) * (p1 - p0) > 0
        if not (moved and persisted):
            return None
        window = hist[(hist["ts"] > base_t) & (hist["ts"] <= t)]
        volume = float(window["volume"].sum())
        if volume + _EPS < r.liquidity_floor:
            return None
        before = at(base_t - w)
        if before is not None:
            prior = p0 - before[0]
            if abs(prior) + _EPS >= thr and prior * (p2 - p0) < 0:
                return None  # (d) the unwinding of a spike that was never confirmed

        row = current[1]
        spread = (
            float(row["ask"] - row["bid"])
            if pd.notna(row["ask"]) and pd.notna(row["bid"])
            else None
        )
        gaps = []
        for venue, q in self._data.markets.get_snapshot(d.contract_id, as_of=t).items():
            if venue == d.venue:
                continue
            other = (q.bid + q.ask) / 2.0 if q.bid is not None and q.ask is not None else q.last
            if other is not None:
                gaps.append(abs(other - p2))
        return Event(
            id=f"evt_market_move_{d.contract_id}_{stamp(t)}",
            created_at=t,
            kind="market_move",
            occurred_at=t,
            payload={
                "contract_id": d.contract_id,
                "venue": d.venue,
                "p_before": round(p0, 6),
                "p_detected": round(p1, 6),
                "p_after": round(p2, 6),
                "delta_pts": round((p2 - p0) * 100.0, 4),
                "window_start": iso(base_t),
                "detected_at": iso(t - db),
                "window_end": iso(t),
                "spread": None if spread is None else round(spread, 6),
                "cross_venue_gap": round(max(gaps), 6) if gaps else None,
                "volume": volume,
            },
        )
