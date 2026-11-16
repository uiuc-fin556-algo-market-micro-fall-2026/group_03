"""``FileStoreAdapter``: a ``DataSource`` over one dataset folder in the canonical format.

The same adapter reads synthetic and recorded datasets; switching data means pointing it at a
different folder. The manifest is read and its ``schema_version`` checked when the adapter is
created; each table is read (and validated against ``harness.data.schema``) on first use and
then cached. The adapter opens only the manifest and the table files named in ``TABLE_PATHS``.

See ``docs/phases/phase-1.md`` §1b "File-store adapter" and ``harness.data.interfaces`` for
the point-in-time rules every method keeps.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any, cast

import pandas as pd

from harness.core.timeutils import ensure_utc
from harness.data.interfaces import (
    RETURNS_COLUMNS,
    ContractInfo,
    Document,
    Entity,
    Quote,
    ReturnFreq,
)
from harness.data.schema import DatasetError, Manifest, read_manifest, read_table


def _words(query: str) -> list[str]:
    return re.findall(r"\w+", query.lower())


# ASSUMPTION: simple keyword search; see docs/decisions.md "Point-in-time semantics".
def _score(words: list[str], haystack: str) -> int | None:
    """Number of keyword hits, or ``None`` if any word is missing. Empty query matches."""
    hay = haystack.lower()
    if not all(w in hay for w in words):
        return None
    return sum(hay.count(w) for w in words)


def _window(df: pd.DataFrame, start: datetime, as_of: datetime, column: str = "ts") -> pd.Series:
    """Boolean mask for ``start <= df[column] <= as_of``, with ``start`` clipped to ``as_of``."""
    # ASSUMPTION: bounds are inclusive. See docs/decisions.md "Point-in-time semantics".
    start = min(ensure_utc(start), as_of)
    mask: pd.Series = (df[column] >= start) & (df[column] <= as_of)
    return mask


def _py(value: Any) -> Any:
    """pandas scalar -> plain Python (NaN/NaT -> None, Timestamp -> datetime)."""
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


class _Tables:
    """Lazy, cached, validated tables of one dataset folder."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _frame(self, name: str, sort_by: list[str]) -> pd.DataFrame:
        df: pd.DataFrame = read_table(self.root, name).to_pandas()
        return df.sort_values(sort_by, kind="mergesort").reset_index(drop=True)

    @cached_property
    def contracts(self) -> dict[tuple[str, str], ContractInfo]:
        rows = read_table(self.root, "contracts").to_pylist()
        infos = [ContractInfo(**row) for row in rows]
        return {(c.contract_id, c.venue): c for c in sorted(infos, key=_contract_key)}

    @cached_property
    def quotes(self) -> pd.DataFrame:
        df = self._frame("quotes", ["ts", "venue", "contract_id"])
        opens = {k: c.opens_at for k, c in self.contracts.items()}
        firsts = df.groupby(["contract_id", "venue"])["ts"].min()
        for key, first_ts in firsts.items():
            cid, venue = cast(tuple[str, str], key)
            if (cid, venue) not in opens:
                raise DatasetError(f"quotes: unknown contract ({cid!r}, {venue!r})")
            if first_ts.to_pydatetime() < opens[(cid, venue)]:
                raise DatasetError(f"quotes: ({cid!r}, {venue!r}) quoted before opens_at")
        return df

    @cached_property
    def bars(self) -> pd.DataFrame:
        return self._frame("bars", ["ticker", "ts"])

    @cached_property
    def factors(self) -> pd.DataFrame:
        return self._frame("factors", ["ts", "factor_id"])

    @cached_property
    def entities(self) -> dict[str, Entity]:
        rows = read_table(self.root, "entities").to_pylist()
        out = {}
        for row in sorted(rows, key=lambda r: r["entity_id"]):
            attributes = json.loads(row.pop("attributes_json"))
            out[row["entity_id"]] = Entity(**row, attributes=attributes)
        return out

    @cached_property
    def documents(self) -> dict[str, Document]:
        rows = read_table(self.root, "documents").to_pylist()
        return {r["doc_id"]: Document(**r) for r in sorted(rows, key=lambda r: r["doc_id"])}


def _contract_key(c: ContractInfo) -> tuple[str, str]:
    return (c.contract_id, c.venue)


def _as_seen(c: ContractInfo, as_of: datetime) -> ContractInfo:
    """Hide the resolution until it is public."""
    # ASSUMPTION: public at resolved_at itself (inclusive), per (contract, venue) row.
    if c.resolved_at is not None and c.resolved_at <= as_of:
        return c
    return c.model_copy(update={"resolved_at": None, "resolution": None})


class _Markets:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def list_contracts(self, *, as_of: datetime) -> list[ContractInfo]:
        as_of = ensure_utc(as_of)
        return [_as_seen(c, as_of) for c in self._t.contracts.values() if c.opens_at <= as_of]

    def get_snapshot(self, contract_id: str, *, as_of: datetime) -> dict[str, Quote]:
        as_of = ensure_utc(as_of)
        q = self._t.quotes
        rows = q[(q["contract_id"] == contract_id) & (q["ts"] <= as_of)]
        latest = rows.groupby("venue", sort=True).tail(1).sort_values("venue")
        return {
            r["venue"]: Quote(**{str(k): _py(v) for k, v in r.items()})
            for r in latest.to_dict("records")
        }

    def get_history(
        self, contract_id: str, start: datetime, *, as_of: datetime, venue: str | None = None
    ) -> pd.DataFrame:
        as_of = ensure_utc(as_of)
        q = self._t.quotes
        mask = _window(q, start, as_of) & (q["contract_id"] == contract_id)
        if venue is not None:
            mask &= q["venue"] == venue
        return q[mask].reset_index(drop=True).copy()

    def search_contracts(self, query: str, *, as_of: datetime) -> list[ContractInfo]:
        words = _words(query)
        return [
            c
            for c in self.list_contracts(as_of=as_of)
            if _score(words, f"{c.contract_id} {c.title} {c.outcome_label}") is not None
        ]


class _Prices:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def get_bars(self, ticker: str, start: datetime, *, as_of: datetime) -> pd.DataFrame:
        as_of = ensure_utc(as_of)
        b = self._t.bars
        return b[_window(b, start, as_of) & (b["ticker"] == ticker)].reset_index(drop=True).copy()

    def get_returns(
        self, ticker: str, start: datetime, *, as_of: datetime, freq: ReturnFreq = "bar"
    ) -> pd.DataFrame:
        if freq not in ("bar", "1D"):
            raise ValueError(f"unknown freq {freq!r} (expected 'bar' or '1D')")
        bars = self.get_bars(ticker, start, as_of=as_of)[["ts", "close"]]
        if freq == "1D":
            # ASSUMPTION: a day is a UTC calendar day; its return is stamped at its last bar,
            # so the latest (possibly partial) day uses the last close at or before as_of.
            bars = bars.groupby(bars["ts"].dt.floor("D"), sort=True).tail(1)
        out = pd.DataFrame(
            {"ts": bars["ts"], "ticker": ticker, "ret": bars["close"].pct_change()}
        ).iloc[1:]
        return out.reset_index(drop=True).astype({"ret": "float64"})[RETURNS_COLUMNS]

    def get_factor_returns(
        self, factor_ids: Sequence[str], start: datetime, *, as_of: datetime
    ) -> pd.DataFrame:
        as_of = ensure_utc(as_of)
        f = self._t.factors
        mask = _window(f, start, as_of) & f["factor_id"].isin(list(factor_ids))
        return f[mask].reset_index(drop=True).copy()


class _Entities:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    # ASSUMPTION: the entities table has no timestamps, so as_of is checked but cannot filter.
    # A recorded dataset that needs dated entities adds a column (schema bump, docs/decisions.md).
    def lookup(self, entity_id: str, *, as_of: datetime) -> Entity | None:
        ensure_utc(as_of)
        return self._t.entities.get(entity_id)

    def search(self, query: str, *, as_of: datetime, kind: str | None = None) -> list[Entity]:
        ensure_utc(as_of)
        words = _words(query)
        return [
            e
            for e in self._t.entities.values()
            if (kind is None or e.kind == kind)
            and _score(words, f"{e.entity_id} {e.name} {e.kind} {json.dumps(e.attributes)}")
            is not None
        ]


class _Text:
    def __init__(self, tables: _Tables) -> None:
        self._t = tables

    def search(
        self, query: str, *, as_of: datetime, actor_id: str | None = None, limit: int = 20
    ) -> list[Document]:
        as_of = ensure_utc(as_of)
        if limit < 1:
            raise ValueError("limit must be at least 1")
        words = _words(query)
        hits: list[tuple[int, Document]] = []
        for d in self._t.documents.values():
            if d.published_at > as_of or (actor_id is not None and actor_id not in d.actor_ids):
                continue
            score = _score(words, f"{d.title} {d.text}")
            if score is not None:
                hits.append((score, d))
        hits.sort(key=lambda h: h[1].doc_id)
        hits.sort(key=lambda h: h[1].published_at, reverse=True)
        hits.sort(key=lambda h: h[0], reverse=True)
        return [d for _, d in hits[:limit]]

    def get(self, doc_id: str, *, as_of: datetime) -> Document | None:
        as_of = ensure_utc(as_of)
        d = self._t.documents.get(doc_id)
        return d if d is not None and d.published_at <= as_of else None


class FileStoreAdapter:
    """``DataSource`` over a canonical dataset folder (synthetic or recorded)."""

    def __init__(self, path: Path | str) -> None:
        root = Path(path)
        if not root.is_dir():
            raise DatasetError(f"dataset folder not found: {root}")
        self._manifest = read_manifest(root)  # checks schema_version
        tables = _Tables(root)
        self._markets = _Markets(tables)
        self._prices = _Prices(tables)
        self._entities = _Entities(tables)
        self._text = _Text(tables)

    @property
    def manifest(self) -> Manifest:
        return self._manifest

    @property
    def markets(self) -> _Markets:
        return self._markets

    @property
    def prices(self) -> _Prices:
        return self._prices

    @property
    def entities(self) -> _Entities:
        return self._entities

    @property
    def text(self) -> _Text:
        return self._text
