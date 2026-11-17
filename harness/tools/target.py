"""Target-data tools: prices, factor returns, entity lookup (design §8, "Target data")."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Self

from pydantic import Field, model_validator

from harness.core.timeutils import UtcDatetime
from harness.tools._frames import RowLimit, recent_records
from harness.tools.context import ToolContext
from harness.tools.registry import LookbackInput, Tool, ToolOutput

# ------------------------------------------------------------------ models


class PriceHistoryIn(LookbackInput):
    ticker: str = Field(min_length=1)
    start: UtcDatetime = Field(description="Earliest bar time (ISO 8601 with time zone).")
    limit: int = RowLimit


class BarRow(ToolOutput):
    ts: datetime  # bar close time
    open: float
    high: float
    low: float
    close: float
    volume: float


class PriceHistoryOut(ToolOutput):
    ticker: str
    rows_total: int
    rows: list[BarRow]  # most recent `limit` bars, newest first


class FactorReturnsIn(LookbackInput):
    factor_ids: list[str] = Field(min_length=1, max_length=10)
    start: UtcDatetime
    limit: int = RowLimit


class FactorRow(ToolOutput):
    ts: datetime
    factor_id: str
    value_return: float


class FactorReturnsOut(ToolOutput):
    rows_total: int
    rows: list[FactorRow]  # newest first


class CompanyLookupIn(LookbackInput):
    entity_id: str | None = Field(default=None, description="Exact entity id.")
    query: str | None = Field(default=None, description="Words to search for instead.")
    kind: str | None = Field(default=None, description="Only entities of this kind (search).")

    @model_validator(mode="after")
    def _one_of(self) -> Self:
        if (self.entity_id is None) == (self.query is None):
            raise ValueError("give exactly one of entity_id or query")
        return self


class EntityRow(ToolOutput):
    entity_id: str
    kind: str
    name: str
    attributes: dict[str, Any]


class CompanyLookupOut(ToolOutput):
    entities: list[EntityRow]


# ------------------------------------------------------------------ functions


def get_price_history(args: PriceHistoryIn, ctx: ToolContext, as_of: datetime) -> PriceHistoryOut:
    df = ctx.data.prices.get_bars(args.ticker, args.start, as_of=as_of)
    cols = ["ts", "open", "high", "low", "close", "volume"]
    rows = [BarRow(**r) for r in recent_records(df, cols, args.limit)]
    return PriceHistoryOut(ticker=args.ticker, rows_total=len(df), rows=rows)


def get_factor_returns(
    args: FactorReturnsIn, ctx: ToolContext, as_of: datetime
) -> FactorReturnsOut:
    df = ctx.data.prices.get_factor_returns(args.factor_ids, args.start, as_of=as_of)
    cols = ["ts", "factor_id", "value_return"]
    rows = [FactorRow(**r) for r in recent_records(df, cols, args.limit)]
    return FactorReturnsOut(rows_total=len(df), rows=rows)


def company_lookup(args: CompanyLookupIn, ctx: ToolContext, as_of: datetime) -> CompanyLookupOut:
    if args.entity_id is not None:
        found = ctx.data.entities.lookup(args.entity_id, as_of=as_of)
        entities = [found] if found is not None else []
    else:
        entities = ctx.data.entities.search(args.query or "", as_of=as_of, kind=args.kind)
    return CompanyLookupOut(entities=[EntityRow(**e.model_dump()) for e in entities])


TOOLS = [
    Tool(
        "get_price_history",
        "Price bars of a ticker from `start` up to now, most recent `limit` bars, newest first.",
        PriceHistoryIn,
        PriceHistoryOut,
        get_price_history,
    ),
    Tool(
        "get_factor_returns",
        "Returns of market factors (e.g. the broad index) from `start` up to now, newest first.",
        FactorReturnsIn,
        FactorReturnsOut,
        get_factor_returns,
    ),
    Tool(
        "company_lookup",
        "Look up an entity (company, actor, ...) by exact `entity_id`, or search by `query`.",
        CompanyLookupIn,
        CompanyLookupOut,
        company_lookup,
    ),
]
