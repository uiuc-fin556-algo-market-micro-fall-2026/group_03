"""A tiny in-memory market for detector tests (imported by bare name, like tests/data/fixture.py).

It implements the parts of ``MarketData`` the detector uses, and records every ``as_of`` it is
asked for so tests can assert nothing was read past the clock.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd

from harness.data.interfaces import ContractInfo, Quote

T0 = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
H = timedelta(hours=1)


def hour(h: float) -> datetime:
    return T0 + timedelta(hours=h)


@dataclass
class StubMarkets:
    quotes: list[Quote] = field(default_factory=list)
    contracts: list[ContractInfo] = field(default_factory=list)
    as_of_calls: list[datetime] = field(default_factory=list)

    def add_series(
        self,
        contract: str,
        venue: str,
        mids: list[float],
        *,
        spread: float = 0.02,
        volume: float = 100.0,
        start: datetime = T0,
    ) -> None:
        for i, m in enumerate(mids):
            self.quotes.append(
                Quote(
                    ts=start + i * H,
                    venue=venue,
                    contract_id=contract,
                    bid=round(m - spread / 2, 6),
                    ask=round(m + spread / 2, 6),
                    last=m,
                    volume=volume,
                )
            )

    def get_history(
        self, contract_id: str, start: datetime, *, as_of: datetime, venue: str | None = None
    ) -> pd.DataFrame:
        self.as_of_calls.append(as_of)
        rows = [
            q.model_dump()
            for q in self.quotes
            if q.contract_id == contract_id
            and start <= q.ts <= as_of
            and (venue is None or q.venue == venue)
        ]
        cols = ["ts", "venue", "contract_id", "bid", "ask", "last", "volume"]
        return pd.DataFrame(rows, columns=cols).sort_values(["ts", "venue"]).reset_index(drop=True)

    def get_snapshot(self, contract_id: str, *, as_of: datetime) -> dict[str, Quote]:
        self.as_of_calls.append(as_of)
        out: dict[str, Quote] = {}
        for q in sorted(self.quotes, key=lambda q: q.ts):
            if q.contract_id == contract_id and q.ts <= as_of:
                out[q.venue] = q
        return out

    def list_contracts(self, *, as_of: datetime) -> list[ContractInfo]:
        self.as_of_calls.append(as_of)
        out = []
        for c in self.contracts:
            if c.opens_at > as_of:
                continue
            if c.resolved_at is not None and c.resolved_at > as_of:
                c = c.model_copy(update={"resolved_at": None, "resolution": None})
            out.append(c)
        return out


@dataclass
class StubData:
    markets: StubMarkets

    def __getattr__(self, name: str) -> Any:  # the detector needs only `markets`
        raise AttributeError(name)


def contract(cid: str, venue: str, *, resolved_at: datetime | None = None) -> ContractInfo:
    return ContractInfo(
        contract_id=cid,
        venue=venue,
        title=cid,
        outcome_label=f"{cid} yes",
        opens_at=T0,
        resolves_at=T0 + timedelta(days=30),
        resolved_at=resolved_at,
        resolution="yes" if resolved_at else None,
    )
