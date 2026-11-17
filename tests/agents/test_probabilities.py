"""Driver probabilities: mid of the venue of record at as_of (ASSUMPTION, open question 16.1)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from tools_samples import AS_OF, FIXTURE

from harness.agents.probabilities import driver_probabilities
from harness.core.models import DriverMarket
from harness.data.filestore import FileStoreAdapter
from harness.data.interfaces import Quote


def market(cid: str, venue: str = "VENUE_A") -> DriverMarket:
    return DriverMarket(
        id=f"mkt_{cid}",
        created_at=AS_OF,
        contract_id=cid,
        venue=venue,
        title=cid,
        outcome_id=f"out_{cid}_yes",
        resolves_at=AS_OF + timedelta(days=5),
    )


def test_mid_of_the_venue_of_record_on_the_fixture() -> None:
    data = FileStoreAdapter(FIXTURE)
    probs = driver_probabilities(data, [market("HOUSE_D"), market("SENATE_D", "VENUE_B")], AS_OF)
    house = probs["HOUSE_D"]
    snap = data.markets.get_snapshot("HOUSE_D", as_of=AS_OF)["VENUE_A"]
    assert house.p == pytest.approx((snap.bid + snap.ask) / 2)  # type: ignore[operator]
    assert (house.method, house.venue, house.quote_ts) == ("mid", "VENUE_A", snap.ts)
    assert (house.bid, house.ask, house.last) == (snap.bid, snap.ask, snap.last)
    assert probs["SENATE_D"].venue == "VENUE_B"
    assert house.quote_ts <= AS_OF  # type: ignore[operator]


class _Markets:
    def __init__(self, quotes: dict[str, dict[str, Quote]]) -> None:
        self.quotes = quotes

    def get_snapshot(self, contract_id: str, *, as_of: Any) -> dict[str, Quote]:
        return self.quotes.get(contract_id, {})


class _Data:
    def __init__(self, quotes: dict[str, dict[str, Quote]]) -> None:
        self.markets = _Markets(quotes)


def quote(**kw: Any) -> Quote:
    base: dict[str, Any] = dict(
        ts=AS_OF, venue="VENUE_A", contract_id="C", bid=0.4, ask=0.5, last=0.45, volume=1.0
    )
    return Quote(**(base | kw))


def test_falls_back_to_last_when_a_side_is_missing() -> None:
    data = _Data({"C": {"VENUE_A": quote(bid=None, last=0.47)}})
    [(cid, p)] = driver_probabilities(data, [market("C")], AS_OF).items()  # type: ignore[arg-type]
    assert (cid, p.p, p.method) == ("C", 0.47, "last")


def test_no_quote_on_the_venue_of_record_gives_none_with_a_note() -> None:
    data = _Data({"C": {"VENUE_B": quote(venue="VENUE_B")}})  # other venue only: never blended
    p = driver_probabilities(data, [market("C")], AS_OF)["C"]  # type: ignore[arg-type]
    assert p.p is None and p.method is None and p.note is not None and "VENUE_A" in p.note


def test_no_price_at_all_gives_none() -> None:
    data = _Data({"C": {"VENUE_A": quote(bid=None, ask=None, last=None)}})
    p = driver_probabilities(data, [market("C")], AS_OF)["C"]  # type: ignore[arg-type]
    assert p.p is None and p.note is not None
