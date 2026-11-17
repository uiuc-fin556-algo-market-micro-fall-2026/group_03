"""Runtime test helpers (imported by bare name, like tests/data/fixture.py).

A tiny in-memory market for detector and router tests, a small world of core objects in a run
store, and builders for each event kind.

It implements the parts of ``MarketData`` the detector uses, and records every ``as_of`` it is
asked for so tests can assert nothing was read past the clock.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd

from harness.core.models import (
    ActorProfile,
    Claim,
    DriverMarket,
    Event,
    ImpactEstimate,
    ImpactTarget,
    Outcome,
)
from harness.data.interfaces import ContractInfo, Quote
from harness.runtime.sources import iso, stamp
from harness.store import RunStore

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


# ------------------------------------------------------------------ a small world in a store


def world(store: RunStore) -> None:
    put = store.objects.put
    for cid in ("C", "D", "E"):
        put(
            DriverMarket(
                id=f"mkt_{cid}",
                created_at=T0,
                contract_id=cid,
                venue="VENUE_A",
                title=cid,
                outcome_id=f"out_{cid}_yes",
                resolves_at=T0 + timedelta(days=30),
            )
        )
        for yes in (True, False):
            put(
                Outcome(
                    id=f"out_{cid}_{'yes' if yes else 'no'}",
                    created_at=T0,
                    label=f"{cid} {yes}",
                    components={cid: yes},
                )
            )
    for t in ("a", "b", "c"):
        put(ImpactTarget(id=f"tgt_{t}", created_at=T0, target_id=t, kind="asset", ticker=t))
    put(ActorProfile(id="act_alice", created_at=T0, name="Alice", kind="person"))
    put(
        Claim(
            id="clm_1",
            created_at=T0,
            text="Alice said so.",
            source_id="doc_0",
            source_url="synthetic://doc_0",
            quoted_span="so",
            retrieved_at=T0,
            published_at=T0,
            confidence=0.7,
            about=["act_alice"],
        )
    )
    est = dict(horizon=timedelta(days=1), method="test")
    put(
        ImpactEstimate(
            id="est_1",
            created_at=T0,
            outcome_id="out_C_yes",
            target_id="tgt_a",
            status="estimated",
            mean=0.01,
            sd=0.01,
            **est,  # type: ignore[arg-type]
        )
    )
    put(
        ImpactEstimate(
            id="est_2",
            created_at=T0 + H,
            outcome_id="out_D_yes",
            target_id="tgt_b",
            status="no_detectable_effect",
            claim_ids=["clm_1"],
            **est,  # type: ignore[arg-type]
        )
    )
    put(
        ImpactEstimate(
            id="est_3",
            created_at=T0 + 2 * H,
            outcome_id="out_C_no",
            target_id="tgt_c",
            status="pending",
            **est,  # type: ignore[arg-type]
        )
    )


def markets_for_world() -> StubMarkets:
    m = StubMarkets(contracts=[contract(c, "VENUE_A") for c in ("C", "D", "E")])
    m.add_series("C", "VENUE_A", [0.40 + 0.01 * i for i in range(48)])
    m.add_series("D", "VENUE_A", [0.60] * 48)
    return m


# ------------------------------------------------------------------ event builders


def move(cid: str, end_h: float, p0: float, p1: float, *, span_h: float = 1.5) -> Event:
    end = hour(end_h)
    return Event(
        id=f"evt_market_move_{cid}_{stamp(end)}",
        created_at=end,
        kind="market_move",
        occurred_at=end,
        payload={
            "contract_id": cid,
            "venue": "VENUE_A",
            "p_before": p0,
            "p_detected": p1,
            "p_after": p1,
            "delta_pts": round((p1 - p0) * 100, 4),
            "window_start": iso(end - timedelta(hours=span_h)),
            "detected_at": iso(end - timedelta(minutes=30)),
            "window_end": iso(end),
            "spread": 0.02,
            "cross_venue_gap": None,
            "volume": 100.0,
        },
    )


def doc(doc_id: str, at_h: float, actors: list[str], *, event_id: str | None = None) -> Event:
    at = hour(at_h)
    return Event(
        id=event_id or f"evt_new_source_{doc_id}",
        created_at=at,
        kind="new_source",
        occurred_at=at,
        payload={
            "doc_id": doc_id,
            "published_at": iso(at),
            "actor_ids": actors,
            "source_type": "news",
            "title": doc_id,
        },
    )


def beat(at_h: float) -> Event:
    at = hour(at_h)
    return Event(
        id=f"evt_heartbeat_{stamp(at)}",
        created_at=at,
        kind="heartbeat",
        occurred_at=at,
        payload={"scheduled_at": iso(at)},
    )


def edit(at_h: float) -> Event:
    at = hour(at_h)
    return Event(
        id="evt_user_edit_001",
        created_at=at,
        kind="user_edit",
        occurred_at=at,
        payload={"description": "x", "changes": {}, "at": iso(at)},
    )


def resolution(cid: str, at_h: float) -> Event:
    at = hour(at_h)
    return Event(
        id=f"evt_resolution_{cid}",
        created_at=at,
        kind="resolution",
        occurred_at=at,
        payload={"contract_id": cid, "venue": "VENUE_A", "value": "yes", "resolved_at": iso(at)},
    )


# ------------------------------------------------------------------ a fake role launcher


class FakeLauncher:
    def __init__(self, written: Sequence[str] = (), fail: bool = False, delay: float = 0) -> None:
        self.calls: list[tuple[Any, list[str], datetime]] = []
        self.written = list(written)
        self.fail = fail
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def launch(self, inst: Any, notes: Sequence[str], as_of: datetime) -> dict[str, Any]:
        with self._lock:
            self.calls.append((inst, list(notes), as_of))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.fail:
                raise RuntimeError("role crashed")
            return {"status": "done", "summary": f"ran {inst.instance_id}", "written": self.written}
        finally:
            with self._lock:
                self.active -= 1
