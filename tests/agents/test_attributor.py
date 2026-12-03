"""The market attributor role (phase-4.md §4b): code first, LLM only when evidence passed.

The world is generated from the coverage test's test-only config (``tests/quant/coverage_world``,
seed 0; never ``truth/``): ``SYN_ENRG`` has a planted beta of -0.08 on ``SENATE_D`` (return per
1.00 change in probability), ``SYN_NUL1`` none.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "quant"))

from coverage_world import END, FACTORS, planted_config  # noqa: E402

from harness.agents.attributor import attribute_driver, run_market_attributor  # noqa: E402
from harness.core.budget import BudgetMeter  # noqa: E402
from harness.core.clock import ReplayClock  # noqa: E402
from harness.core.models import (  # noqa: E402
    MARKET_BETA_UNITS,
    Budget,
    Claim,
    DriverMarket,
    Event,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    Scenario,
)
from harness.core.scenario_config import AnalysisSettings  # noqa: E402
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.llm.client import FakeLLM, LLMResponse, ToolCall, Usage  # noqa: E402
from harness.store import RunStore  # noqa: E402
from harness.synthetic.generator import generate  # noqa: E402
from harness.tools import default_registry  # noqa: E402
from harness.tools.context import ToolContext  # noqa: E402
from harness.tools.knowledge import render_evidence  # noqa: E402

T0 = datetime(2026, 6, 1, tzinfo=UTC)
MOVE = Event(
    id="evt_market_move_SENATE_D_20260731T200000Z",
    created_at=END - timedelta(hours=1),
    kind="market_move",
    occurred_at=END - timedelta(hours=1),
    payload={
        "contract_id": "SENATE_D",
        "venue": "VENUE_A",
        "delta_pts": 8.0,
        "spread": 0.02,
        "cross_venue_gap": 0.01,
        "volume": 100.0,
        "window_end": "2026-07-31T20:00:00Z",
    },
)


@pytest.fixture(scope="module")
def dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("attributor")
    generate(planted_config(0), root / "ds")
    return root / "ds"


def build_store(path: Path, *, targets: tuple[str, ...] = ("SYN_ENRG", "SYN_NUL1")) -> RunStore:
    s = RunStore.open(path, scenario_id="scn_t")
    put = s.objects.put
    put(Scenario(id="scn_t", created_at=T0, question="q", driver_market_ids=["mkt_SENATE_D"]))
    put(
        DriverMarket(
            id="mkt_SENATE_D",
            created_at=T0,
            contract_id="SENATE_D",
            venue="VENUE_A",
            title="t",
            outcome_id="out_SENATE_D_yes",
            resolves_at=END + timedelta(days=30),
        )
    )
    for yes in (True, False):
        put(
            Outcome(
                id=f"out_SENATE_D_{'yes' if yes else 'no'}",
                created_at=T0,
                label="x",
                components={"SENATE_D": yes},
            )
        )
    for t in targets:
        put(ImpactTarget(id=f"tgt_{t}", created_at=T0, target_id=t, kind="asset", ticker=t))
    # a research prior for SYN_ENRG: yes lower than no -> gap sign -1, same as the planted beta
    for side, mean in (("yes", -0.02), ("no", 0.01)):
        put(
            ImpactEstimate(
                id=f"est_a_{side}",
                created_at=T0,
                outcome_id=f"out_SENATE_D_{side}",
                target_id=f"tgt_{targets[0]}",
                status="estimated",
                mean=mean,
                sd=0.01,
                horizon=timedelta(days=1),
                method="test",
            )
        )
    for t in targets[1:]:  # the other targets: honest nulls, so they depend on the driver too
        for side in ("yes", "no"):
            put(
                ImpactEstimate(
                    id=f"est_{t}_{side}",
                    created_at=T0,
                    outcome_id=f"out_SENATE_D_{side}",
                    target_id=f"tgt_{t}",
                    status="no_detectable_effect",
                    horizon=timedelta(days=1),
                    method="test",
                )
            )
    put(MOVE)
    return s


def context(store: RunStore, dataset: Path, *, agent: str = "market_attributor#1") -> ToolContext:
    return ToolContext(
        as_of=END,
        run_id="r",
        scenario_id="scn_t",
        agent_id=agent,
        data=FileStoreAdapter(dataset),
        store=store,
        budget=BudgetMeter(Budget()),
        clock=ReplayClock(start=END, end=END),
        analysis=AnalysisSettings(factor_ids=FACTORS),
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = build_store(tmp_path / "s.sqlite")
    try:
        yield s
    finally:
        s.close()


def reply(*calls: tuple[str, dict[str, Any]]) -> LLMResponse:
    return LLMResponse(
        tool_calls=[ToolCall(id=f"c{i}", name=n, arguments=a) for i, (n, a) in enumerate(calls)],
        model="fake",
        usage=Usage(input_tokens=10, output_tokens=5),
    )


# ------------------------------------------------------------------ the code step


def test_the_code_step_stores_evidence_for_every_dependent_target(
    store: RunStore, dataset: Path
) -> None:
    ctx = context(store, dataset)
    evs = {e.target_id: e for e in attribute_driver(ctx, "SENATE_D")}
    enrg, nul = evs["tgt_SYN_ENRG"], evs["tgt_SYN_NUL1"]
    assert enrg.status == "passed" and enrg.version == 1
    assert enrg.beta is not None and enrg.se is not None
    assert abs(enrg.beta - (-0.08)) < 3.5 * enrg.se and enrg.beta_units == MARKET_BETA_UNITS
    assert nul.status == "no_detectable_market_evidence"
    for e in (enrg, nul):
        assert e.as_of == END and e.created_by == "market_attributor#1"
        assert e.event_id == MOVE.id and e.move_pts == 8.0 and e.venue == "VENUE_A"
        # 4f: all history up to as_of (the dataset's first bar), the shift placebo, one driver
        assert e.lookback_start < END - timedelta(days=55) and e.se_method == "hac_hc3"
        assert e.placebo_method == "circular_shift" and e.driver_controls == []
        assert e.excluded_windows  # the planted macro-shock bar
    again = {e.target_id: e for e in attribute_driver(ctx, "SENATE_D")}
    assert again["tgt_SYN_ENRG"].version == 2
    assert store.objects.history("mev_tgt_SYN_ENRG_SENATE_D")[0] == enrg


def test_every_other_driver_of_the_scenario_is_a_control(store: RunStore, dataset: Path) -> None:
    store.objects.put(
        DriverMarket(
            id="mkt_HOUSE_D",
            created_at=T0,
            contract_id="HOUSE_D",
            venue="VENUE_A",
            title="t",
            outcome_id="out_HOUSE_D_yes",
            resolves_at=END + timedelta(days=30),
        )
    )
    evs = {e.target_id: e for e in attribute_driver(context(store, dataset), "SENATE_D")}
    enrg = evs["tgt_SYN_ENRG"]
    assert enrg.driver_controls == ["HOUSE_D"] and set(enrg.control_betas) == {"HOUSE_D"}
    assert enrg.beta is not None and enrg.se is not None and abs(enrg.beta + 0.08) < 3.5 * enrg.se


def test_a_move_below_the_threshold_never_passes(store: RunStore, dataset: Path) -> None:
    small = MOVE.model_copy(
        update={
            "id": "evt_market_move_SENATE_D_small",
            "payload": {**MOVE.payload, "delta_pts": 2.0},
        }
    )
    store.objects.put(small)
    [*evs] = attribute_driver(context(store, dataset), "SENATE_D")
    assert all(e.status != "passed" and e.move_past_threshold is False for e in evs)


def test_the_opening_pass_waives_only_the_move_condition(store: RunStore, dataset: Path) -> None:
    """7c v2: no move yet (here a small one), so the move condition is waived and recorded."""
    small = MOVE.model_copy(
        update={
            "id": "evt_market_move_SENATE_D_small",
            "payload": {**MOVE.payload, "delta_pts": 2.0},
        }
    )
    store.objects.put(small)
    strict = {e.target_id: e for e in attribute_driver(context(store, dataset), "SENATE_D")}
    opening = {
        e.target_id: e for e in attribute_driver(context(store, dataset), "SENATE_D", opening=True)
    }
    enrg, nul = opening["tgt_SYN_ENRG"], opening["tgt_SYN_NUL1"]
    assert strict["tgt_SYN_ENRG"].status == "no_detectable_market_evidence"
    assert enrg.status == "passed" and enrg.move_condition_waived
    assert enrg.move_past_threshold is False and enrg.multiple_testing_clear is True
    assert nul.status != "passed"  # the regression, placebo and Holm tests still apply
    for tid, e in opening.items():
        assert (e.beta, e.p_value, e.placebo_p) == (
            strict[tid].beta,
            strict[tid].p_value,
            strict[tid].placebo_p,
        )
    assert "move condition waived" in render_evidence(enrg)
    # a later version (a real move) does not inherit the waiver
    again = attribute_driver(context(store, dataset), "SENATE_D")
    assert not any(e.move_condition_waived for e in again)


# ------------------------------------------------------------------ the LLM wrapper


def test_the_llm_writes_claims_only_for_passed_evidence(store: RunStore, dataset: Path) -> None:
    llm = FakeLLM(
        [
            reply(
                (
                    "write_market_claim",
                    {
                        "evidence_id": "mev_tgt_SYN_ENRG_SENATE_D",
                        "text": "The target falls when the driver rises, net of the market.",
                        "flags": [],
                    },
                )
            ),
            reply(("declare_done", {"summary": "one claim"})),
        ]
    )
    ctx = context(store, dataset)
    result = run_market_attributor(
        "SENATE_D", scenario="Question: test", llm=llm, registry=default_registry(), ctx=ctx
    )
    assert result.status == "done" and result.role == "market_attributor"
    system = llm.calls[0].system
    assert "<market_evidence>" in system and "mev_tgt_SYN_ENRG_SENATE_D" in system
    assert '"research_prior_gap_sign": -1' in system and MARKET_BETA_UNITS in system
    offered = {t.name for t in llm.calls[0].tools or []}
    assert "write_market_claim" in offered and "write_claim" not in offered
    [claim] = store.objects.query(Claim)
    assert claim.source_id == "mev_tgt_SYN_ENRG_SENATE_D@v1"
    assert set(result.written) >= {
        "mev_tgt_SYN_ENRG_SENATE_D",
        "mev_tgt_SYN_NUL1_SENATE_D",
        claim.id,
    }
    calls = store.logs.tool_calls(agent_id="market_attributor#1")
    assert calls and all(c.as_of == END for c in calls)


def test_nothing_passed_means_no_llm_call(tmp_path: Path, dataset: Path) -> None:
    with build_store(tmp_path / "null.sqlite", targets=("SYN_NUL1",)) as s:
        llm = FakeLLM([])  # any call would fail
        result = run_market_attributor(
            "SENATE_D", scenario="q", llm=llm, registry=default_registry(), ctx=context(s, dataset)
        )
        assert llm.calls == [] and s.logs.llm_calls() == []
        assert result.steps == 0 and result.summary and "none passed" in result.summary
        [ev] = s.objects.query(MarketEvidence)
        assert ev.status == "no_detectable_market_evidence"


def test_an_exhausted_budget_still_attributes_in_code(store: RunStore, dataset: Path) -> None:
    ctx = context(store, dataset)
    meter = BudgetMeter(Budget(max_llm_calls_per_run=1))
    assert meter.try_acquire_call()
    meter.record_usage(1, 1)
    ctx = ToolContext(**{**ctx.__dict__, "budget": meter})
    result = run_market_attributor(
        "SENATE_D", scenario="q", llm=FakeLLM([]), registry=default_registry(), ctx=ctx
    )
    assert result.status == "budget_exhausted"
    assert {e.status for e in store.objects.query(MarketEvidence)} == {
        "passed",
        "no_detectable_market_evidence",
    }


# ------------------------------------------------------------------ session 4g: Holm


def test_the_code_step_applies_holm_across_the_family(store: RunStore, dataset: Path) -> None:
    evs = {e.target_id: e for e in attribute_driver(context(store, dataset), "SENATE_D")}
    for e in evs.values():
        assert e.family_size == 2 and e.holm_p is not None and e.family_rank in (1, 2)
    enrg = evs["tgt_SYN_ENRG"]
    assert enrg.status == "passed" and enrg.multiple_testing_clear is True
    assert enrg.holm_p is not None and enrg.holm_p <= 0.05


def _row(tid: str, p: float, placebo: float, status: str = "passed") -> tuple[dict, dict]:  # type: ignore[type-arg]
    return {"id": f"mev_{tid}_D"}, {"status": status, "p_value": p, "placebo_p": placebo}


def test_holm_fails_a_borderline_target_in_a_family_of_eight() -> None:
    from harness.agents.attributor import _holm

    rows = [_row("strong", 0.0001, 0.001), _row("border", 0.03, 0.02)]
    rows += [_row(f"n{k}", 0.4, 0.5, "no_detectable_market_evidence") for k in range(6)]
    rows.append(
        ({"id": "mev_short_D"}, {"status": "insufficient_data", "p_value": None, "placebo_p": None})
    )
    _holm(rows, 0.05)
    by = {c["id"]: f for c, f in rows}
    assert by["mev_strong_D"]["status"] == "passed" and by["mev_strong_D"]["family_size"] == 8
    assert by["mev_strong_D"]["holm_p"] == pytest.approx(8 * 0.001)
    border = by["mev_border_D"]
    assert border["status"] == "no_detectable_market_evidence"
    assert border["multiple_testing_clear"] is False and border["holm_p"] == pytest.approx(0.21)
    assert "holm_p" not in by["mev_short_D"]  # no p-values: not in the family


def test_bh_is_only_a_switch_for_the_sensitivity_analysis() -> None:
    from harness.agents.attributor import _holm
    from harness.core.scenario_config import AnalysisSettings

    assert AnalysisSettings().multiple_testing == "holm"  # the rule
    rows = [_row("a", 0.001, 0.001), _row("b", 0.04, 0.03), _row("c", 0.045, 0.02)]
    _holm(rows, 0.05, "bh")
    assert [f["status"] for _, f in rows] == ["passed"] * 3  # Holm would fail b and c
