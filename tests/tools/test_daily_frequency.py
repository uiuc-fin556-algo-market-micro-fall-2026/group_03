"""Phase 4's alignment and attribution on DAILY bars (phase-7.md §7b: config, not new code).

The recorded 2026 dataset has daily bars stamped at 16:00 New York (20:00 / 21:00 UTC across the
clock change), daily factors at the same stamps, a volatility factor stamped at 16:15, and driver
quotes with ``last`` only (no bid/ask). This builds a small dataset of exactly that shape with a
planted beta on one target and none on another, and runs the real tool path on it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import Budget, DriverMarket, Scenario
from harness.core.scenario_config import AnalysisSettings
from harness.data.filestore import FileStoreAdapter
from harness.data.schema import DATASET_SCHEMA_VERSION, Manifest, write_manifest, write_table
from harness.quant.align import align_driver_to_bars
from harness.quant.attribution import attribute
from harness.store import RunStore
from harness.tools import default_registry
from harness.tools.analysis import load_pair
from harness.tools.context import ToolContext

PLANTED = 0.10  # return per 1.00 change in probability
SEEDS = (11, 12, 13)
START = datetime(2026, 8, 17, tzinfo=UTC)
AS_OF = datetime(2026, 11, 14, tzinfo=UTC)
NY = "America/New_York"


def _closes(days: pd.DatetimeIndex, at: time) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(
        [pd.Timestamp.combine(d.date(), at).tz_localize(NY).tz_convert("UTC") for d in days]
    )


def make_dataset(root: Path, seed: int) -> Path:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2026-08-17", "2026-11-13")
    bar_ts = _closes(days, time(16))
    hours = pd.date_range(START, AS_OF, freq="h", inclusive="left")
    logit = np.cumsum(rng.normal(0.0, 0.05, len(hours)))
    prob = 1.0 / (1.0 + np.exp(-logit))
    quotes = pd.DataFrame(
        {
            "ts": hours,
            "venue": "kalshi",
            "contract_id": "DRV_X",
            "bid": None,
            "ask": None,
            "last": prob,
            "volume": 10.0,
        }
    )
    dp = align_driver_to_bars(pd.Series(prob, index=hours), bar_ts).set_index("ts")["dp"]
    mkt = pd.Series(rng.normal(0.0, 0.01, len(bar_ts)), index=bar_ts)
    bars = []
    for ticker, beta in (("EXP", PLANTED), ("NUL", 0.0)):
        ret = beta * dp.reindex(bar_ts).fillna(0.0) + mkt + rng.normal(0.0, 0.002, len(bar_ts))
        close = 100.0 * np.cumprod(1.0 + ret.to_numpy())
        bars.append(
            pd.DataFrame(
                {
                    "ts": bar_ts,
                    "ticker": ticker,
                    "open": close,
                    "high": close * 1.01,
                    "low": close * 0.99,
                    "close": close,
                    "volume": 1000.0,
                }
            )
        )
    factors = pd.concat(
        [
            pd.DataFrame({"ts": bar_ts, "factor_id": "MKT", "value_return": mkt.to_numpy()}),
            pd.DataFrame(
                {
                    "ts": _closes(days, time(16, 15)),  # its own close: never on a bar time
                    "factor_id": "VOL",
                    "value_return": rng.normal(0.0, 0.05, len(days)),
                }
            ),
        ],
        ignore_index=True,
    )
    contracts = pd.DataFrame(
        [
            {
                "contract_id": "DRV_X",
                "venue": "kalshi",
                "title": "Will X happen?",
                "outcome_label": "X happens",
                "opens_at": START,
                "resolves_at": datetime(2026, 11, 20, tzinfo=UTC),
                "resolved_at": None,
                "resolution": None,
            }
        ]
    )
    entities = pd.DataFrame(
        [{"entity_id": "CO_EXP", "kind": "company", "name": "Exp", "attributes_json": "{}"}]
    )
    documents = pd.DataFrame(
        [
            {
                "doc_id": "d1",
                "published_at": START,
                "source_type": "news_summary",
                "source_url": "https://example.org/d1",
                "actor_ids": [],
                "title": "t",
                "text": "x",
            }
        ]
    )
    ds = root / f"daily_{seed}"
    for name, df in (
        ("contracts", contracts),
        ("quotes", quotes),
        ("bars", pd.concat(bars, ignore_index=True)),
        ("factors", factors),
        ("entities", entities),
        ("documents", documents),
    ):
        write_table(ds, name, df)
    write_manifest(
        ds,
        Manifest(
            dataset_id=f"daily_{seed}",
            schema_version=DATASET_SCHEMA_VERSION,
            source="recorded",
            created_at=AS_OF,
            coverage_start=START,
            coverage_end=AS_OF,
            producer="tests",
            producer_version="0",
            inputs_sha256="0" * 64,
        ),
    )
    return ds


def make_ctx(root: Path, seed: int, **analysis: Any) -> ToolContext:
    store = RunStore.open(root / f"s_{seed}.sqlite", scenario_id="scn_d")
    if store.objects.get("scn_d") is None:
        store.objects.put(
            Scenario(id="scn_d", created_at=START, question="q", driver_market_ids=["mkt_DRV_X"])
        )
        store.objects.put(
            DriverMarket(
                id="mkt_DRV_X",
                created_at=START,
                contract_id="DRV_X",
                venue="kalshi",
                title="t",
                outcome_id="out_DRV_X_yes",
                resolves_at=datetime(2026, 11, 20, tzinfo=UTC),
            )
        )
    settings: dict[str, Any] = {
        "factor_ids": ["MKT"],
        "event_estimation_bars": 40,  # daily: about two months of history before an event
        "event_window_bars": 1,
        **analysis,
    }
    return ToolContext(
        as_of=AS_OF,
        run_id="r",
        scenario_id="scn_d",
        agent_id="attributor#1",
        data=FileStoreAdapter(make_dataset(root, seed)),
        store=store,
        budget=BudgetMeter(Budget()),
        clock=ReplayClock(start=AS_OF, end=AS_OF),
        analysis=AnalysisSettings(**settings),
    )


@pytest.fixture(scope="module")
def ctxs(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[int, ToolContext]]:
    root = tmp_path_factory.mktemp("daily")
    out = {s: make_ctx(root, s) for s in SEEDS}
    yield out
    for c in out.values():
        c.store.close()


def test_daily_bars_align_with_last_only_quotes_across_the_clock_change(
    ctxs: dict[int, ToolContext],
) -> None:
    pair = load_pair(ctxs[SEEDS[0]], ticker="EXP", contract_id="DRV_X", start=START, as_of=AS_OF)
    hours = sorted({t.hour for t in pair.dp.index})
    assert hours == [20, 21]  # 16:00 New York before and after 2026-11-01
    assert len(pair.dp) == len(pd.bdate_range("2026-08-17", "2026-11-13")) - 1  # first bar: no dp
    assert pair.returns.index.equals(pair.dp.index) and pair.factors.index.equals(pair.dp.index)


def test_factor_regression_recovers_a_daily_beta(ctxs: dict[int, ToolContext]) -> None:
    reg = default_registry().with_permissions("tester", ["factor_regression"])
    for seed, ctx in ctxs.items():
        res = reg.call(
            "tester",
            "factor_regression",
            {"ticker": "EXP", "contract_id": "DRV_X", "start": "2026-08-17T00:00:00Z"},
            ctx,
        )
        assert res.ok and res.result is not None, res.error
        beta, se = res.result["beta"], res.result["se"]
        assert beta > 0 and abs(beta - PLANTED) < 3 * se, (seed, beta, se)


def test_attribution_runs_on_daily_bars_and_keeps_the_null(ctxs: dict[int, ToolContext]) -> None:
    for seed, ctx in ctxs.items():
        for ticker, expect_pass in (("EXP", True), ("NUL", False)):
            pair = load_pair(ctx, ticker=ticker, contract_id="DRV_X", start=START, as_of=AS_OF)
            out = attribute(
                pair.returns,
                pair.dp,
                pair.factors,
                move_pts=10.0,
                min_move_pts=5.0,
                alpha=0.05,
                confound_factor_sd=3.0,
                placebo_n=200,
                seed=seed,
            )
            assert out.status in {"passed", "no_detectable_market_evidence"}, (seed, ticker)
            if expect_pass:
                assert out.passed, (seed, ticker, out.summary())
            else:
                assert not out.passed, (seed, ticker, out.summary())


def test_event_study_runs_with_daily_window_settings(ctxs: dict[int, ToolContext]) -> None:
    # An evening event: the window is the next day's close, the estimation the 40 bars before.
    reg = default_registry().with_permissions("tester", ["event_study"])
    res = reg.call(
        "tester",
        "event_study",
        {"ticker": "EXP", "event_time": "2026-11-03T23:00:00Z", "start": "2026-08-17T00:00:00Z"},
        ctxs[SEEDS[0]],
    )
    assert res.ok and res.result is not None, res.error
    out = res.result
    assert out["n_estimation"] == 40
    assert (
        out["event_start"].startswith("2026-11-04T21:00") and out["event_end"] == out["event_start"]
    )
    assert out["estimation_end"].startswith("2026-11-03T21:00")


def test_a_factor_stamped_off_the_bars_leaves_nothing_to_regress(
    ctxs: dict[int, ToolContext],
) -> None:
    # VOL closes at 16:15, so no bar time carries it: asking for it is refused or empty,
    # never silently misaligned. (The recorded scenario keeps it out of factor_ids.)
    reg = default_registry().with_permissions("tester", ["factor_regression"])
    res = reg.call(
        "tester",
        "factor_regression",
        {
            "ticker": "EXP",
            "contract_id": "DRV_X",
            "start": "2026-08-17T00:00:00Z",
            "factor_ids": ["MKT", "VOL"],
        },
        ctxs[SEEDS[0]],
    )
    assert not res.ok
