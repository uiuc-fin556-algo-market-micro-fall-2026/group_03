"""Market-data tools: driver contract quotes and search (design §8, "Market data")."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from harness.core.timeutils import UtcDatetime
from harness.tools._frames import RowLimit, mid, recent_records
from harness.tools.context import ToolContext
from harness.tools.registry import LookbackInput, Tool, ToolOutput

# ------------------------------------------------------------------ models


class QuoteRow(ToolOutput):
    ts: datetime
    venue: str
    bid: float | None
    ask: float | None
    last: float | None
    mid: float | None  # (bid + ask) / 2; None when either side is missing
    volume: float


class SnapshotIn(LookbackInput):
    contract_id: str = Field(min_length=1, description="Driver contract id.")


class SnapshotOut(ToolOutput):
    contract_id: str
    quotes: list[QuoteRow]  # latest quote per venue; venues are never blended


class HistoryIn(LookbackInput):
    contract_id: str = Field(min_length=1)
    start: UtcDatetime = Field(description="Earliest quote time (ISO 8601 with time zone).")
    venue: str | None = Field(default=None, description="Only this venue. Default: all.")
    limit: int = RowLimit


class HistoryOut(ToolOutput):
    contract_id: str
    rows_total: int
    rows: list[QuoteRow]  # most recent `limit` rows, newest first


class SearchIn(LookbackInput):
    query: str = Field(description="Words that must all appear in id, title or outcome label.")


class ContractRow(ToolOutput):
    """A contract as an agent sees it. The scheduled close (``resolves_at``) is left out (7c v3):
    a market's real close time comes from when the outcome was called, so it hints at the result.
    ``resolved_at`` and ``resolution`` are shown only once public (the data interface hides them
    before)."""

    contract_id: str
    venue: str
    title: str
    outcome_label: str
    opens_at: datetime
    resolved_at: datetime | None
    resolution: str | None


class SearchOut(ToolOutput):
    contracts: list[ContractRow]


# ------------------------------------------------------------------ functions


def get_market_snapshot(args: SnapshotIn, ctx: ToolContext, as_of: datetime) -> SnapshotOut:
    snap = ctx.data.markets.get_snapshot(args.contract_id, as_of=as_of)
    quotes = [
        QuoteRow(
            ts=q.ts,
            venue=q.venue,
            bid=q.bid,
            ask=q.ask,
            last=q.last,
            mid=mid(q.bid, q.ask),
            volume=q.volume,
        )
        for _, q in sorted(snap.items())
    ]
    return SnapshotOut(contract_id=args.contract_id, quotes=quotes)


def get_market_history(args: HistoryIn, ctx: ToolContext, as_of: datetime) -> HistoryOut:
    df = ctx.data.markets.get_history(args.contract_id, args.start, as_of=as_of, venue=args.venue)
    cols = ["ts", "venue", "bid", "ask", "last", "volume"]
    rows = [
        QuoteRow(**r, mid=mid(r["bid"], r["ask"])) for r in recent_records(df, cols, args.limit)
    ]
    return HistoryOut(contract_id=args.contract_id, rows_total=len(df), rows=rows)


def search_markets(args: SearchIn, ctx: ToolContext, as_of: datetime) -> SearchOut:
    found = ctx.data.markets.search_contracts(args.query, as_of=as_of)
    return SearchOut(
        contracts=[
            ContractRow(**c.model_dump(exclude={"resolves_at"}))  # 7c v3: never the close time
            for c in found
        ]
    )


TOOLS = [
    Tool(
        "get_market_snapshot",
        "Latest quote of a driver contract on each venue (bid, ask, last, mid, volume).",
        SnapshotIn,
        SnapshotOut,
        get_market_snapshot,
    ),
    Tool(
        "get_market_history",
        "Quotes of a driver contract from `start` up to now: the latest `limit`, newest first.",
        HistoryIn,
        HistoryOut,
        get_market_history,
    ),
    Tool(
        "search_markets",
        "Find open contracts whose id, title or outcome label contain every word of `query`.",
        SearchIn,
        SearchOut,
        search_markets,
    ),
]
