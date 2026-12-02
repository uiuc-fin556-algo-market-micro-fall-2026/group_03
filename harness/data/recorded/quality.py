"""Data quality report for a recorded dataset (phase-7.md §7b): ``quality_report(result) -> str``.

Markdown, written by ``scripts/build_recorded.py`` to ``runs/data-quality/<dataset_id>.md``.
It covers gaps, stale quotes, outliers, cross-venue gaps, low-liquidity hours, missing bars and
documents per actor per week. Problems are reported, never smoothed. The scenario-specific checks
(which contracts should sum to what, which joint contract to compare with its marginals) and the
list of known gaps come from the build config, so this module holds no domain words.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

import numpy as np
import pandas as pd

from harness.data.recorded.build import BuildResult
from harness.data.schema import read_table

HOUR = pd.Timedelta(hours=1)


def _md_table(header: list[str], rows: Iterable[Iterable[object]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(_fmt(v) for v in r) + " |" for r in rows]
    return out


def _fmt(v: object) -> str:
    if isinstance(v, float):
        return "—" if np.isnan(v) else f"{v:.4g}"
    if isinstance(v, pd.Timestamp):
        return v.strftime("%Y-%m-%d %H:%M") if not pd.isna(v) else "—"
    if isinstance(v, pd.Timedelta):
        return str(v).replace("0 days ", "")
    return str(v)


def _hourly_prices(quotes: pd.DataFrame) -> pd.DataFrame:
    """Hour-end grid × contract: the latest priced quote at or before each hour end (ffilled)."""
    priced = quotes[quotes["last"].notna()].copy()
    if priced.empty:
        return pd.DataFrame()
    wide = priced.pivot_table(index="ts", columns="contract_id", values="last", aggfunc="last")
    idx = pd.DatetimeIndex(wide.index)
    grid = pd.date_range(idx.min().ceil(HOUR), idx.max().ceil(HOUR), freq=HOUR)
    out = wide.reindex(wide.index.union(grid)).ffill().reindex(grid)
    # Leave an hour empty for a contract before its first quote or after its last one.
    for cid in out.columns:
        seen = pd.DatetimeIndex(wide[cid].dropna().index)
        first, last = seen.min(), seen.max()
        out.loc[(out.index < first) | (out.index > last.ceil(HOUR)), cid] = np.nan
    return out


def _gap_stats(values: pd.Series) -> tuple[float, float, float]:
    """``(median, p95, max)`` of ``|values|``; NaN when empty."""
    v = values.dropna().abs()
    if v.empty:
        return (float("nan"),) * 3
    return float(v.median()), float(v.quantile(0.95)), float(v.max())


def _robust_outliers(returns: pd.Series, mads: float) -> pd.Series:
    r = returns.dropna()
    if len(r) < 5:
        return r.iloc[0:0]
    med = r.median()
    scale = 1.4826 * (r - med).abs().median()
    if scale == 0:
        return r.iloc[0:0]
    return r[(r - med).abs() > mads * scale]


def quality_report(result: BuildResult) -> str:
    d = result.dataset_dir
    t = {
        n: read_table(d, n).to_pandas()
        for n in ("contracts", "quotes", "bars", "factors", "entities", "documents")
    }
    m = result.manifest
    q_cfg = result.config.quality
    roles = {c.contract_id: c.role for c in result.contracts_config.contracts}
    events = {c.contract_id: c.event_ticker for c in result.contracts_config.contracts}
    lines: list[str] = [
        f"# Data quality report — `{m.dataset_id}`",
        "",
        f"- Built {m.created_at:%Y-%m-%d %H:%M} UTC by `{m.producer}` {m.producer_version}; "
        f"schema {m.schema_version}; source `{m.source}`.",
        f"- Coverage: {m.coverage_start:%Y-%m-%d %H:%M} → {m.coverage_end:%Y-%m-%d %H:%M} UTC.",
        f"- `inputs_sha256`: `{m.inputs_sha256}` over {len(result.inputs)} files.",
        "- Rows: " + ", ".join(f"{k} {v:,}" for k, v in result.tables.items()) + ".",
        "",
        "This report lists problems; the builder fixes none of them silently. Fixes that were made "
        "are listed under each section and in the manifest notes.",
        "",
        "## Known gaps",
        "",
    ]
    lines += [f"- {g}" for g in q_cfg.known_gaps] or ["- (none listed in the build config)"]
    lines += ["", "## Manifest notes", ""] + [f"- {n}" for n in m.notes]

    # ------------------------------------------------------------- markets
    quotes, contracts = t["quotes"], t["contracts"]
    qs = result.quotes
    lines += [
        "",
        "## Markets",
        "",
        f"- Venues: {', '.join(sorted(contracts['venue'].unique()))}. "
        + (
            "One venue only, so there is no cross-venue gap to measure."
            if contracts["venue"].nunique() == 1
            else "Cross-venue gaps: see the table below."
        ),
        f"- Trades mapped: {qs.trades:,} (block trades: {qs.block_trades}, kept in volume, never "
        f"in `last`); trades on unmapped tickers ignored: {qs.unmapped_trades:,}.",
        f"- 1-minute quote buckets: {qs.buckets:,}; buckets with only block trades (no `last`): "
        f"{qs.block_only_buckets}.",
        "- No bid/ask in the source: every quote has `last` only, so spreads cannot be measured "
        "and the harness uses its fallback spread.",
        "",
        "### Per contract",
        "",
    ]
    rows = []
    hourly_volume = {}
    for _, c in contracts.sort_values("contract_id").iterrows():
        cid = c["contract_id"]
        cq = quotes[quotes["contract_id"] == cid].sort_values("ts")
        priced = cq[cq["last"].notna()]
        gaps = priced["ts"].diff().dropna()
        vol = cq.set_index("ts")["volume"].resample(HOUR, label="right", closed="right").sum()
        hourly_volume[cid] = vol
        med = float(vol.median()) if len(vol) else float("nan")
        empty_hours = int((vol == 0).sum())
        low = int(((vol > 0) & (vol < q_cfg.low_volume_share * med)).sum()) if med > 0 else 0
        after = int((cq["ts"] > c["resolved_at"]).sum()) if pd.notna(c["resolved_at"]) else 0
        rows.append(
            [
                cid,
                roles.get(cid, "?"),
                c["opens_at"],
                priced["ts"].min() if len(priced) else pd.NaT,
                priced["ts"].max() if len(priced) else pd.NaT,
                len(priced),
                f"{cq['volume'].sum():,.0f}",
                gaps.median() if len(gaps) else pd.NaT,
                gaps.max() if len(gaps) else pd.NaT,
                f"{len(vol)} / {empty_hours} / {low}",
                after,
            ]
        )
    lines += _md_table(
        [
            "contract",
            "role",
            "opens_at (stand-in)",
            "first price",
            "last price",
            "priced minutes",
            "volume",
            "median gap",
            "longest gap (stale)",
            "hours / no trades / low volume",
            "quotes after resolved_at",
        ],
        rows,
    )
    lines += [
        "",
        f"Low volume = an hour with trades but less than {q_cfg.low_volume_share:.0%} of that "
        "contract's median hourly volume. A quote after `resolved_at` comes from a trade in the "
        "last minute before close: buckets are stamped at their end (docs/decisions.md).",
    ]

    # Longest stale stretches of the drivers.
    lines += ["", "### Longest gaps between priced quotes (drivers)", ""]
    stale_rows = []
    for cid in [k for k, v in roles.items() if v == "driver"]:
        priced = quotes[(quotes["contract_id"] == cid) & quotes["last"].notna()].sort_values("ts")
        g = priced["ts"].diff()
        for i in g.nlargest(5).index:
            stale_rows.append([cid, priced.loc[i, "ts"] - g[i], priced.loc[i, "ts"], g[i]])
    lines += _md_table(["contract", "from", "to", "gap"], stale_rows)

    # Jumps that revert.
    jump_rows = []
    for cid, cq in quotes[quotes["last"].notna()].groupby("contract_id"):
        p = cq.sort_values("ts")[["ts", "last"]].reset_index(drop=True)
        prev, nxt = p["last"].shift(1), p["last"].shift(-1)
        jump = (p["last"] - prev).abs() * 100
        back = (nxt - prev).abs() * 100
        hit = p[(jump >= q_cfg.jump_pts) & (back <= q_cfg.revert_pts)]
        for i, r in hit.iterrows():
            jump_rows.append([cid, r["ts"], prev[i], r["last"], nxt[i]])
    lines += [
        "",
        f"### Outliers: moves of {q_cfg.jump_pts:g}+ points that revert within "
        f"{q_cfg.revert_pts:g} on the next quote",
        "",
        f"{len(jump_rows)} found" + (" (first 30 listed)." if len(jump_rows) > 30 else "."),
        "",
    ]
    if jump_rows:
        lines += _md_table(["contract", "ts", "before", "price", "after"], jump_rows[:30])

    hourly = _hourly_prices(quotes)
    if not hourly.empty:
        lines += ["", "### Consistency between contracts (hourly, latest price)", ""]
        crows = []
        for ev in sorted(set(events.values())):
            members = [k for k, v in events.items() if v == ev and k in hourly.columns]
            if len(members) >= 2:
                s = hourly[members].sum(axis=1, min_count=len(members)) - 1.0
                crows.append([f"sum of {ev} contracts − 1", *_gap_stats(s), int(s.notna().sum())])
        for chk in q_cfg.sum_checks:
            if not set(chk.sum_of) <= set(hourly.columns):
                continue
            total = hourly[chk.sum_of].sum(axis=1, min_count=len(chk.sum_of))
            target = hourly[chk.equals] if isinstance(chk.equals, str) else float(chk.equals)
            s = total - target
            crows.append([chk.label, *_gap_stats(s), int(s.notna().sum())])
        header = ["check", "median abs gap", "p95 abs gap", "max abs gap", "hours"]
        lines += _md_table(header, crows)
        lines += ["", "Gaps are in probability units (0.01 = 1 point)."]
        if q_cfg.dependence_checks:
            lines += ["", "### Joint contract vs product of marginals (hourly)", ""]
            drows = []
            for dc in q_cfg.dependence_checks:
                need = [dc.joint, *dc.marginals]
                if not set(need) <= set(hourly.columns):
                    continue
                prod = hourly[dc.marginals].prod(axis=1, min_count=len(dc.marginals))
                diff = (hourly[dc.joint] - prod).dropna()
                drows.append(
                    [
                        dc.label,
                        float(diff.median()) if len(diff) else float("nan"),
                        float(diff.min()) if len(diff) else float("nan"),
                        float(diff.max()) if len(diff) else float("nan"),
                        len(diff),
                    ]
                )
            lines += _md_table(["check", "median (joint − product)", "min", "max", "hours"], drows)
            lines += [
                "",
                "Positive = the market prices the outcomes as positively dependent. The harness's "
                "copula estimates this dependence from the drivers' own history instead.",
            ]

    # ------------------------------------------------------------- prices
    bars = t["bars"]
    eq = result.equity
    all_days = sorted(bars["ts"].unique())
    expected = len(all_days)
    rets = bars.sort_values("ts").groupby("ticker")["close"].pct_change()
    bars = bars.assign(ret=rets)
    outliers: list[list[object]] = []
    for ticker, b in bars.groupby("ticker"):
        hit = _robust_outliers(b.set_index("ts")["ret"], q_cfg.outlier_mads)
        outliers += [[ticker, ts, float(r)] for ts, r in hit.items()]
    missing = []
    for ticker, b in bars.groupby("ticker"):
        gone = sorted(set(all_days) - set(b["ts"]))
        if gone:
            missing.append([ticker, len(gone), ", ".join(f"{pd.Timestamp(x):%m-%d}" for x in gone)])
    short = sorted(
        ((k, len(v), min(v.values())) for k, v in eq.short_days.items()),
        key=lambda x: -x[1],
    )
    lines += [
        "",
        "## Prices (daily bars)",
        "",
        f"- {bars['ticker'].nunique()} tickers, {expected} trading days "
        f"({pd.Timestamp(all_days[0]):%Y-%m-%d} → {pd.Timestamp(all_days[-1]):%Y-%m-%d}).",
        f"- Minute bars read: {eq.minutes:,}; outside the regular session and excluded: "
        f"{eq.minutes_outside_session:,}.",
        f"- Missing daily bars (ticker-days absent while other tickers have a bar): "
        f"{sum(r[1] for r in missing)}.",
        f"- Days below a full 390-minute session (minutes without trades are absent in the "
        f"source, not filled): {sum(r[1] for r in short):,} ticker-days across "
        f"{len(short)} tickers.",
        "",
    ]
    if missing:
        lines += _md_table(["ticker", "missing days", "dates"], missing) + [""]
    if short:
        lines += _md_table(["ticker", "short days", "fewest minutes in a day"], short) + [""]
    lines += [
        f"### Outliers: daily returns beyond {q_cfg.outlier_mads:g} robust sds of the ticker's own",
        "",
        f"{len(outliers)} found. Listed for checking, not removed: a real news day looks the same.",
        "",
    ]
    if outliers:
        outliers.sort(key=lambda r: str(r[1]))
        lines += _md_table(["ticker", "bar", "return"], outliers)

    # ------------------------------------------------------------- factors
    factors = t["factors"]
    bar_ts = set(bars["ts"])
    frows = []
    for fid, f in factors.groupby("factor_id"):
        off = int((~f["ts"].isin(bar_ts)).sum())
        n_out = len(_robust_outliers(f.set_index("ts")["value_return"], q_cfg.outlier_mads))
        frows.append([fid, len(f), f["ts"].min(), f["ts"].max(), off, n_out])
    lines += ["", "## Factors (daily returns)", ""]
    lines += _md_table(["factor", "days", "first", "last", "not at a bar time", "outliers"], frows)
    lines += [""] + [f"- Dropped before computing returns: {x}" for x in result.factors.dropped]
    lines += [
        "- A factor stamped off the bar times never enters a regression (attribution keeps only "
        "common timestamps); that is intended for a series that closes later than the bars.",
    ]

    # ------------------------------------------------------------- documents
    docs, ents = t["documents"], t["entities"]
    ns = result.news
    names = dict(
        zip(
            ents.loc[ents["kind"] == "actor", "entity_id"],
            ents.loc[ents["kind"] == "actor", "name"],
            strict=True,
        )
    )
    last_resolution = contracts["resolved_at"].max()
    lines += [
        "",
        "## Documents",
        "",
        f"- {len(docs)} documents; source types: "
        + ", ".join(f"{k} {v}" for k, v in docs["source_type"].value_counts().items())
        + ".",
        f"- Published after the last contract resolution ({_fmt(last_resolution)} UTC): "
        f"{int((docs['published_at'] > last_resolution).sum())} (invisible until then).",
        f"- Moved later by a time shift: {len(ns.shifted)} ({', '.join(ns.shifted) or 'none'}).",
        f"- Date-only times stamped at the end of the day by the builder: {len(ns.date_only)}.",
        f"- Tagged from a tag source: {ns.tagged_by_source}; with no actor at all: {ns.untagged}.",
        "",
        "### Documents per actor per week (ISO weeks, by `published_at`)",
        "",
    ]
    week = docs["published_at"].dt.tz_convert("UTC").dt.strftime("%G-W%V")
    weeks = sorted(week.unique())
    counts: dict[str, dict[str, int]] = {}
    for ids, w in zip(docs["actor_ids"], week, strict=True):
        for a in list(ids) or ["(no actor)"]:
            counts.setdefault(a, {}).setdefault(w, 0)
            counts[a][w] += 1
    order = sorted(counts, key=lambda a: (a == "(no actor)", -sum(counts[a].values()), a))
    wrows = [
        [names.get(a, a), sum(counts[a].values()), *[counts[a].get(w, "") for w in weeks]]
        for a in order
    ]
    lines += _md_table(["actor", "total", *weeks], wrows)
    zero = [names[a] for a, n in ns.per_actor.items() if n == 0]
    lines += ["", f"Actors with no documents: {', '.join(zero) if zero else 'none'}."]

    lines += ["", "## Inputs", ""]
    lines += _md_table(["file", "sha256"], [[k, f"`{v[:16]}…`"] for k, v in result.inputs.items()])
    lines += [
        "",
        "Entity attributes are copied as configured: "
        + json.dumps(result.config.equity.entity_attributes)
        + ".",
    ]
    return "\n".join(lines) + "\n"
