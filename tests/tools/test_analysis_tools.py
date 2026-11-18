"""Analysis tools (phase-4.md §4a) end to end on generated synthetic data with a known answer.

A test-only generator config (not a ``truth/`` folder) plants ``beta = -0.08`` of ``SYN_ENRG`` on
``SENATE_D`` and none on ``SYN_NUL1``, in the tools' units: return per 1.00 change in probability
(= 100 points), the generator's "return per unit dp". It also plants one macro-shock bar that
moves the driver and the market factor together. Five seeds, so no single draw is picked.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import Budget, DriverMarket, Scenario
from harness.core.scenario_config import AnalysisSettings
from harness.data.filestore import FileStoreAdapter
from harness.quant.align import BETA_UNITS, DP_UNITS
from harness.store import RunStore
from harness.synthetic.config import JumpDay, ShockDay, SyntheticConfig
from harness.synthetic.configs import MINI, _drivers
from harness.synthetic.generator import generate
from harness.tools import default_registry
from harness.tools.context import ToolContext
from harness.tools.registry import Registry

PLANTED = -0.08  # return per 1.00 change in probability, the generator's units
SEEDS = (1, 2, 3, 4, 5)
FACTORS = ["MKT", "SECTOR_ENERGY", "SECTOR_UTIL", "RATES"]
SHOCK = datetime(2026, 7, 15, 15, tzinfo=UTC)
END = datetime(2026, 8, 28, 21, tzinfo=UTC)
START = "2026-06-02T00:00:00Z"
TOOLS = ["factor_regression", "event_study", "placebo_test", "bootstrap_ci"]


def u(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)  # type: ignore[misc]


def planted_config(seed: int) -> SyntheticConfig:
    targets = [
        t.model_copy(update={"beta": {"SENATE_D": PLANTED}, "noise_sd": 0.001})
        if t.ticker == "SYN_ENRG"
        else t.model_copy(update={"beta": {}, "noise_sd": 0.001})
        if t.ticker == "SYN_NUL1"
        else t
        for t in MINI.targets
    ]
    drivers = [
        d.model_copy(update={"sigma": 0.02})
        for d in _drivers(gov_b_opens=u(2026, 6, 10), gov_lag=timedelta(days=2))
    ]
    update: dict[str, Any] = {
        "name": f"analysis_test_{seed}",
        "seed": seed,
        "start": u(2026, 6, 1),
        "end": END,
        "resolution_published_at": u(2026, 8, 28, 6),
        "election_day": date(2026, 8, 27),
        "drivers": drivers,
        "targets": targets,
        "jump_days": [JumpDay(at=u(2026, 6, 24, 1), kind="debate", jump_sd={"SENATE_D": 1.0})],
        "shock_days": [
            ShockDay(
                at=SHOCK, factor_size={"MKT": 0.03, "RATES": 0.02}, driver_size={"SENATE_D": 1.2}
            )
        ],
    }
    return SyntheticConfig.model_validate(MINI.model_copy(update=update).model_dump())


@dataclass
class World:
    ctx: ToolContext
    reg: Registry
    store: RunStore


def make_world(root: Path, seed: int, *, as_of: datetime = END, **analysis: Any) -> World:
    ds = root / f"ds_{seed}"
    if not ds.exists():
        generate(planted_config(seed), ds)
    store = RunStore.open(root / f"s_{seed}_{as_of:%m%d%H}.sqlite", scenario_id="scn_t")
    if store.objects.get("scn_t") is None:
        store.objects.put(
            Scenario(
                id="scn_t",
                created_at=u(2026, 6, 1),
                question="q",
                driver_market_ids=["mkt_SENATE_D"],
            )
        )
        store.objects.put(
            DriverMarket(
                id="mkt_SENATE_D",
                created_at=u(2026, 6, 1),
                contract_id="SENATE_D",
                venue="VENUE_A",
                title="t",
                outcome_id="out_SENATE_D_yes",
                resolves_at=u(2026, 9, 1),
            )
        )
    ctx = ToolContext(
        as_of=as_of,
        run_id="r",
        scenario_id="scn_t",
        agent_id="attributor#1",
        data=FileStoreAdapter(ds),
        store=store,
        budget=BudgetMeter(Budget()),
        clock=ReplayClock(start=as_of, end=as_of),
        analysis=AnalysisSettings(factor_ids=FACTORS, **analysis),
    )
    return World(ctx, default_registry().with_permissions("tester", TOOLS), store)


@pytest.fixture(scope="module")
def worlds(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[int, World]]:
    root = tmp_path_factory.mktemp("analysis")
    out = {seed: make_world(root, seed) for seed in SEEDS}
    yield out
    for w in out.values():
        w.store.close()


def call(w: World, tool: str, **args: Any) -> dict[str, Any]:
    res = w.reg.call("tester", tool, {"start": START, **args}, w.ctx)
    assert res.ok, res.error
    assert res.result is not None
    return res.result


# ------------------------------------------------------------------ known answers


@pytest.mark.parametrize("seed", SEEDS)
def test_the_planted_beta_is_recovered_in_the_same_units(
    worlds: dict[int, World], seed: int
) -> None:
    out = call(worlds[seed], "factor_regression", ticker="SYN_ENRG", contract_id="SENATE_D")
    assert out["beta_units"] == BETA_UNITS and out["dp_units"] == DP_UNITS
    assert out["beta"] < 0  # the planted sign
    assert abs(out["beta"] - PLANTED) < 3.5 * out["se"], out
    assert out["p_value"] < 1e-6


@pytest.mark.parametrize("seed", SEEDS)
def test_a_zero_beta_target_shows_no_significant_beta(worlds: dict[int, World], seed: int) -> None:
    out = call(worlds[seed], "factor_regression", ticker="SYN_NUL1", contract_id="SENATE_D")
    assert abs(out["beta"]) < 3.5 * out["se"], out


@pytest.mark.parametrize("seed", SEEDS)
def test_the_shock_bar_is_flagged_and_excluded(worlds: dict[int, World], seed: int) -> None:
    out = call(worlds[seed], "factor_regression", ticker="SYN_ENRG", contract_id="SENATE_D")
    flagged = [datetime.fromisoformat(c["ts"]) for c in out["confounded"]]
    assert any(SHOCK <= t <= SHOCK + timedelta(hours=1) for t in flagged), out["confounded"]
    assert out["excluded"] == len(flagged) and out["n"] == out["bars"] - len(flagged)
    kept = call(
        worlds[seed],
        "factor_regression",
        ticker="SYN_ENRG",
        contract_id="SENATE_D",
        exclude_confounded=False,
    )
    assert kept["excluded"] == 0 and kept["n"] == kept["bars"]


def test_placebo_separates_a_real_effect_from_none(worlds: dict[int, World]) -> None:
    w = worlds[1]
    real = call(w, "placebo_test", ticker="SYN_ENRG", contract_id="SENATE_D")
    null = call(w, "placebo_test", ticker="SYN_NUL1", contract_id="SENATE_D")
    assert real["p_value"] < 0.05 and null["p_value"] > 0.05
    assert real["event_windows"] and real["window_bars"] == 3
    assert real["n"] == AnalysisSettings().placebo_windows
    shock_bars = {c["ts"] for c in real["confounded"]}
    assert not shock_bars & set(real["event_windows"])  # confounded bars are never events
    assert call(w, "placebo_test", ticker="SYN_ENRG", contract_id="SENATE_D") == real  # seeded


def test_bootstrap_interval_contains_the_regression_beta(worlds: dict[int, World]) -> None:
    w = worlds[2]
    reg = call(w, "factor_regression", ticker="SYN_ENRG", contract_id="SENATE_D")
    boot = call(w, "bootstrap_ci", ticker="SYN_ENRG", contract_id="SENATE_D", n_boot=200)
    assert boot["beta"] == pytest.approx(reg["beta"]) and boot["low"] < boot["beta"] < boot["high"]
    assert boot["beta_units"] == BETA_UNITS and boot["n_boot"] == 200 and boot["level"] == 0.8


def test_event_study_on_the_shock_shows_the_factor_adjusted_move(worlds: dict[int, World]) -> None:
    out = call(worlds[1], "event_study", ticker="SYN_NUL1", event_time="2026-07-15T15:00:00Z")
    assert out["event_start"].startswith("2026-07-15T15:30") and out["n_estimation"] == 70
    assert abs(out["t"]) < 4  # a null target: the factor model absorbs the macro shock


# ------------------------------------------------------------------ contract


def test_outputs_are_json_numbers_only(worlds: dict[int, World]) -> None:
    for tool in TOOLS:
        args: dict[str, Any] = {"ticker": "SYN_ENRG"}
        if tool == "event_study":
            args["event_time"] = "2026-06-24T01:00:00Z"
        else:
            args["contract_id"] = "SENATE_D"
        out = call(worlds[3], tool, **args)
        assert json.loads(json.dumps(out)) == out
        assert not any(isinstance(v, list) and len(v) > 200 for v in out.values())  # no raw series


def test_nothing_after_as_of_is_read(tmp_path: Path) -> None:
    early = u(2026, 7, 10, 21)
    w = make_world(tmp_path, 4, as_of=early)
    try:
        out = call(w, "factor_regression", ticker="SYN_ENRG", contract_id="SENATE_D")
        full = make_world(tmp_path, 4)
        try:
            later = call(full, "factor_regression", ticker="SYN_ENRG", contract_id="SENATE_D")
        finally:
            full.store.close()
        assert out["bars"] < later["bars"]
        assert all(datetime.fromisoformat(c["ts"]) <= early for c in out["confounded"])
        res = w.reg.call(
            "tester",
            "factor_regression",
            {
                "start": START,
                "ticker": "SYN_ENRG",
                "contract_id": "SENATE_D",
                "as_of": "2026-08-01T00:00:00Z",
            },
            w.ctx,
        )
        assert res.ok and res.as_of_clipped and res.result and res.result["bars"] == out["bars"]
    finally:
        w.store.close()


@pytest.mark.parametrize(
    ("args", "match"),
    [
        ({"ticker": "SYN_ENRG", "contract_id": "HOUSE_D"}, "not a driver"),
        ({"ticker": "SYN_ENRG", "contract_id": "SENATE_D", "factor_ids": ["NOPE"]}, "factor"),
        ({"ticker": "NOPE", "contract_id": "SENATE_D"}, "no bars"),
    ],
)
def test_bad_calls_are_rejected_with_a_reason(
    worlds: dict[int, World], args: dict[str, Any], match: str
) -> None:
    res = worlds[5].reg.call("tester", "factor_regression", {"start": START, **args}, worlds[5].ctx)
    assert not res.ok and res.error is not None and match in res.error.message


def test_no_configured_factors_is_rejected(tmp_path: Path) -> None:
    w = make_world(tmp_path, 1)
    try:
        ctx = ToolContext(**{**w.ctx.__dict__, "analysis": AnalysisSettings()})
        res = w.reg.call(
            "tester",
            "factor_regression",
            {"start": START, "ticker": "SYN_ENRG", "contract_id": "SENATE_D"},
            ctx,
        )
        assert not res.ok and res.error is not None and "analysis.factor_ids" in res.error.message
    finally:
        w.store.close()
