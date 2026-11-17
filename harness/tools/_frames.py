"""DataFrame -> plain rows for tool outputs (shared by the market and target tools)."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd
from pydantic import Field

DEFAULT_ROWS = 200
MAX_ROWS = 1000

RowLimit = Field(
    default=DEFAULT_ROWS,
    ge=1,
    le=MAX_ROWS,
    description=f"At most this many rows, newest first (default {DEFAULT_ROWS}).",
)


def _plain(value: Any) -> Any:
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, float) and math.isnan(value):
        return None
    if hasattr(value, "item"):  # numpy scalar
        return _plain(value.item())
    return value


def recent_records(df: pd.DataFrame, columns: list[str], limit: int) -> list[dict[str, Any]]:
    """The last ``limit`` rows of ``df`` (sorted oldest first) as dicts, **newest first**.

    Newest first so that both ``limit`` and the registry's truncation (which keeps the head of a
    list) keep the most recent rows. NaN becomes None.
    """
    rows = df.tail(limit)[columns].iloc[::-1].to_dict("records")
    return [{str(k): _plain(v) for k, v in row.items()} for row in rows]


def mid(bid: float | None, ask: float | None) -> float | None:
    return None if bid is None or ask is None else (bid + ask) / 2.0
