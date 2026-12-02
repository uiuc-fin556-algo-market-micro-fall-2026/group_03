"""Regular-session 1-minute bars -> daily canonical bars; the stock manifest -> companies.

Daily bar for one ticker and exchange date: open = first minute's open, high / low = extremes, close
= last minute's close, volume = sum. It is stamped at the exchange close (e.g. 16:00
America/New_York) converted to UTC, so it is visible only once the session is over and the clock
change is handled by the time zone, not a fixed offset. See docs/decisions.md, "Recorded dataset:
daily bars and daily factors".
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from datetime import time
from typing import Any

import pandas as pd

from harness.data.recorded.config import EquityConfig
from harness.data.recorded.kalshi import RecordedDataError

MINUTE_COLUMNS = ["symbol", "timestamp_utc", "open", "high", "low", "close", "volume"]
FULL_SESSION_MINUTES = 390


@dataclass
class EquityStats:
    minutes: int = 0
    minutes_outside_session: int = 0
    days_per_ticker: dict[str, int] = field(default_factory=dict)
    # ticker -> {exchange date: regular minutes present}, only days below a full session
    short_days: dict[str, dict[str, int]] = field(default_factory=dict)


def read_minutes(raw: bytes | Any) -> pd.DataFrame:
    src = io.BytesIO(raw) if isinstance(raw, bytes) else raw
    df = pd.read_csv(src, usecols=MINUTE_COLUMNS, dtype={"symbol": str})
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True, format="ISO8601")
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="raise").astype(float)
    return df


def stamp(day: Any, at: time, tz: str) -> pd.Timestamp:
    """``day`` (a date) at exchange time ``at`` in ``tz``, as UTC."""
    local = pd.Timestamp.combine(pd.Timestamp(day).date(), at).tz_localize(tz)
    return local.tz_convert("UTC")


def daily_bars(minutes: pd.DataFrame, cfg: EquityConfig) -> tuple[pd.DataFrame, EquityStats]:
    stats = EquityStats(minutes=len(minutes))
    if minutes.duplicated(["symbol", "timestamp_utc"]).any():
        raise RecordedDataError("duplicate minute bars")
    local = minutes["timestamp_utc"].dt.tz_convert(cfg.exchange_tz)
    clock = local.dt.time
    # A minute bar stamped at its start; the last regular one starts one minute before the close.
    in_session = (clock >= cfg.session_open) & (clock < cfg.close_time)
    stats.minutes_outside_session = int((~in_session).sum())
    m = minutes[in_session].copy()
    m["day"] = local[in_session].dt.date
    m = m.sort_values(["symbol", "timestamp_utc"], kind="mergesort")
    g = m.groupby(["symbol", "day"], sort=True)
    bars = g.agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
        n=("close", "size"),
    ).reset_index()
    for symbol, sub in bars.groupby("symbol"):
        stats.days_per_ticker[str(symbol)] = len(sub)
        short = sub[sub["n"] < FULL_SESSION_MINUTES]
        if len(short):
            stats.short_days[str(symbol)] = {
                str(d): int(n) for d, n in zip(short["day"], short["n"], strict=True)
            }
    bars["ts"] = [stamp(d, cfg.close_time, cfg.exchange_tz) for d in bars["day"]]
    bars = bars.rename(columns={"symbol": "ticker"})
    out = bars[["ts", "ticker", "open", "high", "low", "close", "volume"]]
    return out.sort_values(["ts", "ticker"], kind="mergesort").reset_index(drop=True), stats


def company_entities(manifest: pd.DataFrame, cfg: EquityConfig, tickers: list[str]) -> pd.DataFrame:
    """``CO_<ticker>`` company rows for the tickers with bars (same shape as synthetic data)."""
    need = {"ticker", "company", *cfg.entity_attributes}
    missing = need - set(manifest.columns)
    if missing:
        raise RecordedDataError(f"stock manifest lacks columns {sorted(missing)}")
    if manifest["ticker"].duplicated().any():
        raise RecordedDataError("stock manifest lists a ticker twice")
    unknown = sorted(set(tickers) - set(manifest["ticker"]))
    if unknown:
        raise RecordedDataError(f"bars for tickers not in the manifest: {unknown}")
    rows = []
    for _, r in manifest[manifest["ticker"].isin(tickers)].iterrows():
        attrs = {"ticker": r["ticker"], **{k: r[k] for k in cfg.entity_attributes}}
        rows.append(
            {
                "entity_id": f"CO_{r['ticker']}",
                "kind": "company",
                "name": r["company"],
                "attributes_json": json.dumps(attrs, sort_keys=True, ensure_ascii=False),
            }
        )
    return pd.DataFrame(rows)
