"""Driver probabilities used by the aggregator (phase-2.md §2d).

ASSUMPTION (open question §16.1, docs/decisions.md "Aggregator: v1 rules"): the probability of
a driver is the mid ``(bid + ask) / 2`` of its latest quote on the venue of record at ``as_of``;
``last`` when a side is missing; none (the forecast is then pending) when there is no price.
Venues are never blended. Each probability keeps the quote it came from, for its footnote.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from harness.core.models import DriverMarket
from harness.data.interfaces import DataSource

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DriverProbability:
    contract_id: str
    venue: str
    p: float | None
    method: Literal["mid", "last"] | None
    quote_ts: datetime | None = None
    bid: float | None = None
    ask: float | None = None
    last: float | None = None
    note: str | None = None


def driver_probabilities(
    data: DataSource, markets: Sequence[DriverMarket], as_of: datetime
) -> dict[str, DriverProbability]:
    out: dict[str, DriverProbability] = {}
    for m in markets:
        q = data.markets.get_snapshot(m.contract_id, as_of=as_of).get(m.venue)
        if q is None:
            out[m.contract_id] = DriverProbability(
                contract_id=m.contract_id,
                venue=m.venue,
                p=None,
                method=None,
                note=f"no quote on {m.venue} at or before {as_of.isoformat()}",
            )
            continue
        p: float | None
        method: Literal["mid", "last"] | None
        if q.bid is not None and q.ask is not None:
            p, method = (q.bid + q.ask) / 2.0, "mid"
        elif q.last is not None:
            p, method = q.last, "last"
        else:
            p, method = None, None
        note = None if p is not None else f"quote on {m.venue} has no bid/ask or last"
        if p is not None:
            p = min(max(p, 0.0), 1.0)
        log.info("driver %s: p=%s by %s on %s (venue of record)", m.contract_id, p, method, m.venue)
        out[m.contract_id] = DriverProbability(
            contract_id=m.contract_id,
            venue=m.venue,
            p=p,
            method=method,
            quote_ts=q.ts,
            bid=q.bid,
            ask=q.ask,
            last=q.last,
            note=note,
        )
    return out
