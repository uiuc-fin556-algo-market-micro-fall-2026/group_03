"""The data interfaces. Agents, tools and analysis code see data only through these.

Point-in-time guarantee (CLAUDE.md rule 2), for every implementation:

- Every method takes ``as_of`` (keyword-only, tz-aware). A naive datetime raises ``ValueError``.
- Nothing returned has a timestamp after ``as_of``. Boundaries are inclusive: a row stamped
  exactly ``as_of`` is visible.
- A ``start`` after ``as_of`` is clipped to ``as_of``; it is never an error and never a leak.
- Something that exists only in the future gives an empty result or ``None``, not an exception.
- Contracts with ``opens_at > as_of`` are invisible; ``resolution`` and ``resolved_at`` are ``None``
  until ``resolved_at <= as_of``.
- The same call with the same ``as_of`` always returns the same result.

Single items come back as small frozen records; time series come back as pandas DataFrames
with the canonical columns of ``harness.data.schema``, sorted by time. Callers may modify
returned DataFrames; that never changes what the source returns next time.

See ``docs/phases/phase-1.md`` §1b "Interfaces".
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from harness.core.timeutils import UtcDatetime
from harness.data.schema import Manifest

ReturnFreq = Literal["bar", "1D"]
"""``"bar"``: simple return from each bar's close to the next. ``"1D"``: from each UTC day's
last close to the next day's last close, stamped at that day's last bar."""

RETURNS_COLUMNS = ["ts", "ticker", "ret"]


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ContractInfo(_Record):
    """One contract on one venue, as visible at some ``as_of``."""

    contract_id: str
    venue: str
    title: str
    outcome_label: str
    opens_at: UtcDatetime
    resolves_at: UtcDatetime
    resolved_at: UtcDatetime | None = None  # None until public
    resolution: Literal["yes", "no"] | None = None  # None until public


class Quote(_Record):
    """One market quote. Prices are probabilities in [0, 1]."""

    ts: UtcDatetime
    venue: str
    contract_id: str
    bid: float | None
    ask: float | None
    last: float | None
    volume: float = Field(ge=0.0)


class Entity(_Record):
    """A company, actor or other named thing. ``attributes`` is free-form, per scenario."""

    entity_id: str
    kind: str
    name: str
    attributes: dict[str, Any]


class Document(_Record):
    """One text document."""

    doc_id: str
    published_at: UtcDatetime
    source_type: str
    source_url: str
    actor_ids: list[str]
    title: str
    text: str


@runtime_checkable
class MarketData(Protocol):
    def list_contracts(self, *, as_of: datetime) -> list[ContractInfo]:
        """All contracts open at ``as_of``, sorted by ``(contract_id, venue)``."""
        ...

    def get_snapshot(self, contract_id: str, *, as_of: datetime) -> dict[str, Quote]:
        """Latest quote at or before ``as_of`` for each venue; ``{}`` if none yet."""
        # ASSUMPTION: venues are never blended here (open question §16.1).
        ...

    def get_history(
        self, contract_id: str, start: datetime, *, as_of: datetime, venue: str | None = None
    ) -> pd.DataFrame:
        """Quotes with ``start <= ts <= as_of`` (``quotes`` columns), sorted by ``(ts, venue)``."""
        ...

    def search_contracts(self, query: str, *, as_of: datetime) -> list[ContractInfo]:
        """Open contracts whose id, title or outcome label contain every word of ``query``."""
        ...


@runtime_checkable
class PriceData(Protocol):
    def get_bars(self, ticker: str, start: datetime, *, as_of: datetime) -> pd.DataFrame:
        """Bars with ``start <= ts <= as_of`` (``bars`` columns), sorted by ``ts``."""
        ...

    def get_returns(
        self, ticker: str, start: datetime, *, as_of: datetime, freq: ReturnFreq = "bar"
    ) -> pd.DataFrame:
        """Simple returns from bars in ``[start, as_of]``; columns ``RETURNS_COLUMNS``.

        The first period in the window has no previous close and is dropped.
        """
        ...

    def get_factor_returns(
        self, factor_ids: Sequence[str], start: datetime, *, as_of: datetime
    ) -> pd.DataFrame:
        """Factor rows with ``start <= ts <= as_of`` (``factors`` columns), sorted by time."""
        ...


@runtime_checkable
class EntityData(Protocol):
    def lookup(self, entity_id: str, *, as_of: datetime) -> Entity | None: ...

    def search(self, query: str, *, as_of: datetime, kind: str | None = None) -> list[Entity]:
        """Entities whose id, name, kind or attributes contain every word of ``query``."""
        ...


@runtime_checkable
class TextData(Protocol):
    def search(
        self, query: str, *, as_of: datetime, actor_id: str | None = None, limit: int = 20
    ) -> list[Document]:
        """Documents published at or before ``as_of`` that contain every word of ``query``
        (title + text, case-insensitive). Sorted by number of matches (most first), then
        ``published_at`` (newest first), then ``doc_id``. An empty query matches everything.
        """
        ...

    def get(self, doc_id: str, *, as_of: datetime) -> Document | None:
        """The document, or ``None`` if it is unknown or published after ``as_of``."""
        ...


@runtime_checkable
class DataSource(Protocol):
    """Everything one dataset offers, behind the point-in-time guarantee."""

    @property
    def manifest(self) -> Manifest: ...

    @property
    def markets(self) -> MarketData: ...

    @property
    def prices(self) -> PriceData: ...

    @property
    def entities(self) -> EntityData: ...

    @property
    def text(self) -> TextData: ...
