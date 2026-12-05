"""Kalshi trades and market metadata -> canonical ``contracts`` and ``quotes`` tables.

Quotes come from trades, grouped into 1-minute buckets and stamped at the bucket's END, so a price
is never visible before the trade that set it (at most 59 s late):

- ``last``: ``yes_price`` of the bucket's last non-block trade; null if the bucket holds only block
  trades (block trades are negotiated off the order book);
- ``volume``: the sum of ``size`` over every trade in the bucket, block trades included;
- ``bid`` / ``ask``: null; the export has no order book.

See docs/decisions.md, "Recorded dataset: Kalshi contracts and quotes".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from harness.data.recorded.config import ContractsConfig

TRADE_COLUMNS = [
    "ts_utc",
    "ticker",
    "yes_price",
    "no_price",
    "size",
    "taker_side",
    "is_block_trade",
    "trade_id",
]
BUCKET = pd.Timedelta(minutes=1)


class RecordedDataError(ValueError):
    """Raw data disagrees with the config or breaks a point-in-time rule."""


@dataclass
class QuoteStats:
    trades: int = 0
    block_trades: int = 0
    buckets: int = 0
    block_only_buckets: int = 0
    unmapped_trades: int = 0
    per_contract_trades: dict[str, int] = field(default_factory=dict)


# A markets file keyed by ticker names some fields differently; they are renamed to the list form.
_KEYED_FIELDS = {"event_title": "title", "rules": "rules_primary", "event": "event_ticker"}


def parse_markets(raw: bytes) -> dict[str, dict[str, Any]]:
    """``markets.json`` keyed by ticker: a list of markets (each with ``ticker``), or an object
    already keyed by ticker whose fields are renamed by ``_KEYED_FIELDS``. A keyed file carries no
    result: ``result`` is None."""
    items = json.loads(raw)
    if isinstance(items, list):
        return {str(m["ticker"]): m for m in items}
    if isinstance(items, dict):
        out: dict[str, dict[str, Any]] = {}
        for ticker, m in items.items():
            if not isinstance(m, dict):
                raise RecordedDataError(f"markets.json: {ticker} is not an object")
            if "result" in m:
                raise RecordedDataError(f"markets.json: {ticker} carries a result")
            row = {_KEYED_FIELDS.get(str(k), str(k)): v for k, v in m.items()}
            out[str(ticker)] = {**row, "ticker": str(ticker), "result": None}
        return out
    raise RecordedDataError("markets.json must be a list of markets or an object keyed by ticker")


def merge_markets(parts: list[dict[str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    """Markets of sources with different tickers; stops if a ticker repeats."""
    out: dict[str, dict[str, Any]] = {}
    for part in parts:
        both = sorted(set(out) & set(part))
        if both:
            raise RecordedDataError(f"ticker in more than one market source: {both[:5]}")
        out |= part
    return out


def add_trades(main: pd.DataFrame, extra: list[tuple[str, pd.DataFrame]]) -> pd.DataFrame:
    """Trades of further sources (other tickers, any time). Stops if a ticker or trade_id is
    shared with another source."""
    frames = [main]
    seen = set(main["ticker"])
    for name, df in extra:
        both = sorted(seen & set(df["ticker"]))
        if both:
            raise RecordedDataError(f"{name}: tickers already in another source: {both[:5]}")
        seen |= set(df["ticker"])
        frames.append(df)
    out = pd.concat(frames, ignore_index=True)
    dup = out["trade_id"][out["trade_id"].duplicated()]
    if len(dup):
        raise RecordedDataError(f"trade_id repeated across sources: {sorted(dup.astype(str))[:5]}")
    return out


def contracts_table(cfg: ContractsConfig, markets: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """One row per mapped contract; stops if ``markets.json`` disagrees with the mapping."""
    rows = []
    for c in cfg.contracts:
        m = markets.get(c.ticker)
        if m is None:
            raise RecordedDataError(f"{c.ticker}: not in markets.json")
        close = pd.Timestamp(m["close_time"]).tz_convert("UTC")
        problems = []
        if m.get("result") != c.resolution:
            problems.append(f"result {m.get('result')!r} != {c.resolution!r}")
        if close != pd.Timestamp(c.close_time):
            problems.append(f"close_time {close} != {c.close_time}")
        if m.get("title") != c.title:
            problems.append(f"title {m.get('title')!r} != {c.title!r}")
        if " ".join(str(m.get("rules_primary", "")).split()) != " ".join(c.rules_primary.split()):
            problems.append("rules_primary differs")
        if problems:
            raise RecordedDataError(
                f"{c.ticker}: markets.json disagrees with the mapping: {problems}"
            )
        rows.append(
            {
                "contract_id": c.contract_id,
                "venue": cfg.venue,
                "title": c.title,
                "outcome_label": c.outcome_label,
                "opens_at": c.opens_at,
                "resolves_at": c.close_time,
                # no result in the export: not resolved in the dataset
                "resolved_at": c.close_time if c.resolution is not None else None,
                "resolution": c.resolution,
            }
        )
    return pd.DataFrame(rows)


def read_trades(raw: bytes | Any) -> pd.DataFrame:
    """Parse the trades CSV (bytes or a file object)."""
    import io

    src = io.BytesIO(raw) if isinstance(raw, bytes) else raw
    df = pd.read_csv(src, usecols=TRADE_COLUMNS, dtype={"ticker": str, "taker_side": str})
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True, format="ISO8601")
    block = df["is_block_trade"].astype(str).str.lower()
    if not block.isin(["true", "false"]).all():
        raise RecordedDataError("is_block_trade must be True/False")
    df["is_block_trade"] = block == "true"
    for col in ("yes_price", "size"):
        df[col] = pd.to_numeric(df[col], errors="raise").astype(float)
    if ((df["yes_price"] < 0) | (df["yes_price"] > 1)).any():
        raise RecordedDataError("yes_price outside [0, 1] (expected dollars per $1 contract)")
    if (df["size"] < 0).any():
        raise RecordedDataError("negative trade size")
    return df


def join_trades(parts: list[tuple[str, pd.DataFrame]]) -> pd.DataFrame:
    """Join trade files given earliest first. Stops if windows overlap or a trade_id repeats."""
    for (a, x), (b, y) in zip(parts, parts[1:], strict=False):
        if len(x) and len(y) and x["ts_utc"].max() >= y["ts_utc"].min():
            raise RecordedDataError(
                f"{a} ends at {x['ts_utc'].max()}, not before {b} starts at {y['ts_utc'].min()}"
            )
    df = pd.concat([x for _, x in parts], ignore_index=True)
    dup = df["trade_id"][df["trade_id"].duplicated()]
    if len(dup):
        raise RecordedDataError(f"trade_id repeated across files: {sorted(dup.astype(str))[:5]}")
    return df


def opens_at_from_trades(cfg: ContractsConfig, trades: pd.DataFrame) -> ContractsConfig:
    """Each contract's stand-in opens_at = the first trade of its event in ``trades``."""
    out = []
    for c in cfg.contracts:
        tickers = [x.ticker for x in cfg.contracts if x.event_ticker == c.event_ticker]
        ts = trades.loc[trades["ticker"].isin(tickers), "ts_utc"]
        if ts.empty:
            raise RecordedDataError(f"{c.contract_id}: no trade of event {c.event_ticker}")
        out.append(c.model_copy(update={"opens_at": ts.min().to_pydatetime()}))
    return cfg.model_copy(update={"contracts": out})


def quotes_table(cfg: ContractsConfig, trades: pd.DataFrame) -> tuple[pd.DataFrame, QuoteStats]:
    """1-minute quotes per mapped contract. Trades on unmapped tickers are counted and ignored."""
    stats = QuoteStats()
    by_ticker = {c.ticker: c for c in cfg.contracts}
    mapped = trades["ticker"].isin(by_ticker)
    stats.unmapped_trades = int((~mapped).sum())
    t = trades[mapped].copy()
    stats.trades = len(t)
    stats.block_trades = int(t["is_block_trade"].sum())
    for ticker, c in by_ticker.items():
        sub = t[t["ticker"] == ticker]
        stats.per_contract_trades[c.contract_id] = len(sub)
        if len(sub) and sub["ts_utc"].min() < pd.Timestamp(c.opens_at):
            raise RecordedDataError(f"{ticker}: trade before opens_at {c.opens_at}")
        # close times are whole seconds; a trade within that second is not after the close
        if len(sub) and sub["ts_utc"].max().floor("s") > pd.Timestamp(c.close_time):
            raise RecordedDataError(f"{ticker}: trade after close_time {c.close_time}")
    if t.empty:
        return _empty_quotes(), stats

    t["contract_id"] = t["ticker"].map({k: v.contract_id for k, v in by_ticker.items()})
    # A trade at exactly hh:mm:00.000000 belongs to the bucket that ends then (stamp >= trade time).
    t["ts"] = t["ts_utc"].dt.ceil(BUCKET)
    t = t.sort_values(["contract_id", "ts_utc"], kind="mergesort")
    volume = t.groupby(["contract_id", "ts"], sort=True)["size"].sum()
    priced = t[~t["is_block_trade"]]
    last = priced.groupby(["contract_id", "ts"], sort=True)["yes_price"].last()
    out = volume.to_frame("volume").join(last.rename("last"), how="left").reset_index()
    out["venue"] = cfg.venue
    out["bid"] = None
    out["ask"] = None
    out["last"] = out["last"].astype(object).where(out["last"].notna(), None)
    stats.buckets = len(out)
    stats.block_only_buckets = int(out["last"].isna().sum())
    out = out.sort_values(["ts", "contract_id"], kind="mergesort").reset_index(drop=True)
    return out[["ts", "venue", "contract_id", "bid", "ask", "last", "volume"]], stats


def _empty_quotes() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ts": pd.Series(dtype="datetime64[us, UTC]"),
            "venue": pd.Series(dtype=str),
            "contract_id": pd.Series(dtype=str),
            "bid": pd.Series(dtype=object),
            "ask": pd.Series(dtype=object),
            "last": pd.Series(dtype=object),
            "volume": pd.Series(dtype=float),
        }
    )
