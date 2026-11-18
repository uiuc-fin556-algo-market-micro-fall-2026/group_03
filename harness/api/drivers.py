"""Driver odds per venue at ``as_of`` (phase-5.md §5a, added in the 5a plan): Overview driver
cards (big probability, both venues, 7-day change, sparkline), the odds chart with event markers,
and Compare's odds then -> now.

Read through the data interfaces at ``as_of`` (nothing later exists there). The probability of
record is the forecaster's own: :func:`harness.agents.probabilities.driver_probabilities` on the
venue of record, 1 / 0 once the contract's resolution is public. The series is the last quote of
each hour (ASSUMPTION: hourly is enough for a chart; docs/decisions.md "API: drivers").
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta

import pandas as pd

from harness.agents.probabilities import driver_probabilities
from harness.api.models import DriverMarker, DriverOut, DriversOut, QuotePoint, VenueOdds
from harness.api.queries import meta
from harness.api.runs import ApiError, ReadAt, parse_as_of
from harness.core.models import DriverMarket, Event, Outcome
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import ContractInfo, DataSource, Quote

CHANGE_WINDOW = timedelta(days=7)
DEFAULT_SERIES = timedelta(days=30)


def _p(bid: float | None, ask: float | None, last: float | None) -> float | None:
    if bid is not None and ask is not None:
        return (bid + ask) / 2.0
    return last


def _num(v: object) -> float | None:
    if not isinstance(v, int | float):
        return None  # None, or a missing value pandas left
    return None if math.isnan(v) else float(v)


def _series(
    data: DataSource, contract_id: str, venue: str, start: datetime, r: ReadAt
) -> list[QuotePoint]:
    df = data.markets.get_history(contract_id, start, as_of=r.as_of, venue=venue)
    if df.empty:
        return []
    df = df.sort_values("ts")
    df = df.assign(hour=pd.to_datetime(df["ts"], utc=True).dt.floor("h"))
    out = []
    for _, row in df.groupby("hour", sort=True).tail(1).iterrows():
        bid, ask, last = _num(row["bid"]), _num(row["ask"]), _num(row["last"])
        p = _p(bid, ask, last)
        if p is None:
            continue
        ts = row["ts"]
        out.append(
            QuotePoint(
                ts=ensure_utc(ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts),
                p=min(max(p, 0.0), 1.0),
                bid=bid,
                ask=ask,
            )
        )
    return out


def _venue(
    data: DataSource,
    m: DriverMarket,
    venue: str,
    q: Quote | None,
    then: Quote | None,
    info: ContractInfo | None,
    start: datetime,
    r: ReadAt,
) -> VenueOdds:
    p = _p(q.bid, q.ask, q.last) if q else None
    p_then = _p(then.bid, then.ask, then.last) if then else None
    resolved = info is not None and info.resolved_at is not None and info.resolved_at <= r.as_of
    return VenueOdds(
        venue=venue,
        of_record=venue == m.venue,
        p=p,
        method=("mid" if q.bid is not None and q.ask is not None else "last")
        if q and p is not None
        else None,
        quote_ts=q.ts if q else None,
        bid=q.bid if q else None,
        ask=q.ask if q else None,
        spread=q.ask - q.bid if q and q.bid is not None and q.ask is not None else None,
        volume=q.volume if q else None,
        p_7d_ago=p_then,
        change_7d=p - p_then if p is not None and p_then is not None else None,
        resolution=info.resolution if resolved and info is not None else None,
        resolved_at=info.resolved_at if resolved and info is not None else None,
        series=_series(data, m.contract_id, venue, start, r),
    )


def _markers(events: list[Event], contract_id: str) -> list[DriverMarker]:
    out = []
    for e in events:
        pl = e.payload
        if e.kind not in ("market_move", "resolution") or pl.get("contract_id") != contract_id:
            continue
        out.append(
            DriverMarker(
                event_id=e.id,
                kind=e.kind,
                at=e.occurred_at,
                venue=pl.get("venue") if isinstance(pl.get("venue"), str) else None,
                p_before=pl.get("p_before")
                if isinstance(pl.get("p_before"), int | float)
                else None,
                p_after=pl.get("p_after") if isinstance(pl.get("p_after"), int | float) else None,
                value=pl.get("value") if isinstance(pl.get("value"), str) else None,
            )
        )
    return sorted(out, key=lambda x: (x.at, x.event_id))


def drivers(r: ReadAt, data: DataSource | None, *, series_from: str | None = None) -> DriversOut:
    if data is None:
        raise ApiError(409, "the run's dataset is not available, so its odds can't be read")
    start = parse_as_of(series_from) or r.as_of - DEFAULT_SERIES
    if start > r.as_of:
        raise ApiError(422, "series_from must not be after as_of")
    view = r.store.objects.as_of(r.as_of)
    markets = sorted(view.query(DriverMarket), key=lambda m: m.contract_id)
    outcomes = {o.id: o for o in view.query(Outcome)}
    record = driver_probabilities(data, markets, r.as_of)
    contracts = data.markets.list_contracts(as_of=r.as_of)
    events = view.query(Event)
    out = []
    for m in markets:
        now = data.markets.get_snapshot(m.contract_id, as_of=r.as_of)
        then = data.markets.get_snapshot(m.contract_id, as_of=r.as_of - CHANGE_WINDOW)
        infos = {c.venue: c for c in contracts if c.contract_id == m.contract_id}
        venues = sorted(set(now) | set(infos) | {m.venue})
        odds = [_venue(data, m, v, now.get(v), then.get(v), infos.get(v), start, r) for v in venues]
        rec = next(o for o in odds if o.of_record)
        p_record = record[m.contract_id].p
        if rec.resolution is not None:
            p_record = 1.0 if rec.resolution == "yes" else 0.0
        label = outcomes[m.outcome_id].label if m.outcome_id in outcomes else None
        out.append(
            DriverOut(
                driver=m,
                outcome_label=label,
                probability_of_record=p_record,
                venues=odds,
                markers=_markers(events, m.contract_id),
            )
        )
    return DriversOut(meta=meta(r), series_from=start, drivers=out)
