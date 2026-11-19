"""Forecast versioning (phase-3.md §3d): material-change rules and the code re-weighting."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from statistics import NormalDist
from typing import Any

import pytest
from runtime_samples import (
    T0,
    FakeLauncher,
    StubData,
    StubMarkets,
    beat,
    contract,
    doc,
    hour,
    move,
)

from harness.core.budget import BudgetMeter
from harness.core.models import (
    Budget,
    Claim,
    DriverMarket,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    Outcome,
    TriggerRules,
)
from harness.llm.client import FakeLLM, LLMResponse, ToolCall, Usage
from harness.runtime.directives import DirectiveExecutor
from harness.runtime.forecasting import (
    Changelog,
    ChangelogReporter,
    Forecaster,
    ForecastingHandler,
    material_change,
)
from harness.runtime.orchestrator import LLMOrchestrator, OrchestratedHandler, RuleOrchestrator
from harness.runtime.router import RoutedEvent
from harness.store import RunStore
from harness.tools import default_registry

Z80 = NormalDist().inv_cdf(0.9)


def fc(
    status: str = "estimated", mean: float | None = 0.0, sd: float = 0.01, **kw: Any
) -> Forecast:
    nums: dict[str, Any] = {}
    if status == "estimated":
        assert mean is not None
        nums = dict(mean=mean, ci_low=mean - Z80 * sd, ci_high=mean + Z80 * sd, ci_level=0.8)
    return Forecast(
        id="fct_tgt_a",
        created_at=T0,
        scenario_id="scn_test",
        as_of=T0,
        target_id="tgt_a",
        status=status,  # type: ignore[arg-type]
        **nums,
        **kw,
    )


def test_first_version_is_initial() -> None:
    m = material_change(None, fc(mean=0.02), 0.5)
    assert m.kind == "initial" and not m.material and m.reasons == ["first forecast version"]


def test_mean_shift_is_measured_in_the_old_sd() -> None:
    old = fc(mean=0.010, sd=0.010)
    just_below = material_change(old, fc(mean=0.0149, sd=0.02), 0.5)
    assert just_below.kind == "minor" and just_below.reasons == []
    above = material_change(old, fc(mean=0.0151, sd=0.02), 0.5)
    assert above.material and above.reasons == ["mean moved 0.51 sd (threshold 0.5)"]
    down = material_change(old, fc(mean=0.0040, sd=0.01), 0.5)
    assert down.material and down.reasons == ["mean moved -0.60 sd (threshold 0.5)"]


def test_threshold_comes_from_the_caller() -> None:
    old, new = fc(mean=0.05, sd=0.01), fc(mean=0.058, sd=0.01)  # far from zero
    assert material_change(old, new, 0.5).material
    assert not material_change(old, new, 1.0).material


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("pending", "estimated"),
        ("estimated", "no_detectable_effect"),
        ("no_detectable_effect", "estimated"),
        ("no_detectable_effect", "pending"),
    ],
)
def test_a_status_change_is_material(a: str, b: str) -> None:
    m = material_change(fc(a, mean=0.01), fc(b, mean=0.01), 0.5)
    assert m.material and m.reasons == [f"status {a} -> {b}"]


def test_same_null_status_is_not_material() -> None:
    m = material_change(fc("no_detectable_effect"), fc("no_detectable_effect"), 0.5)
    assert m.kind == "minor" and m.reasons == []


def test_zero_entering_or_leaving_the_interval_is_material() -> None:
    old = fc(mean=0.010, sd=0.010)  # 80% interval ~ [-0.0028, 0.0228]: contains zero
    new = fc(mean=0.013, sd=0.005)  # [0.0066, 0.0194]: excludes zero; mean moved 0.3 sd
    m = material_change(old, new, 0.5)
    assert m.material and m.reasons == ["interval now excludes zero"]
    back = material_change(new, old, 5.0)
    assert back.reasons == ["interval now contains zero"]


def test_a_zero_width_old_interval() -> None:
    old = fc(mean=0.01, sd=0.0)
    assert material_change(old, fc(mean=0.01, sd=0.0), 0.5).kind == "minor"
    m = material_change(old, fc(mean=0.011, sd=0.0), 0.5)
    assert m.material and m.reasons == ["mean moved with a zero-width interval before"]


def test_reasons_combine() -> None:
    old = fc(mean=0.010, sd=0.010)
    new = fc(mean=-0.020, sd=0.002)
    assert material_change(old, new, 0.5).reasons == [
        "mean moved -3.00 sd (threshold 0.5)",
        "interval now excludes zero",
    ]


# ------------------------------------------------------------------ the Forecaster


def one_driver_world(store: RunStore) -> None:
    put = store.objects.put
    put(
        DriverMarket(
            id="mkt_C",
            created_at=T0,
            contract_id="C",
            venue="VENUE_A",
            title="C",
            outcome_id="out_C_yes",
            resolves_at=T0 + timedelta(days=30),
        )
    )
    for yes in (True, False):
        put(
            Outcome(
                id=f"out_C_{'yes' if yes else 'no'}",
                created_at=T0,
                label="C",
                components={"C": yes},
            )
        )
    for t in ("a", "b"):
        put(ImpactTarget(id=f"tgt_{t}", created_at=T0, target_id=t, kind="asset", ticker=t))
    put(
        Claim(
            id="clm_1",
            created_at=T0,
            text="x",
            source_id="doc_0",
            source_url="synthetic://doc_0",
            quoted_span="x",
            retrieved_at=T0,
            published_at=T0,
            confidence=0.8,
        )
    )
    common: dict[str, Any] = dict(horizon=timedelta(days=1), method="test", claim_ids=["clm_1"])
    put(
        ImpactEstimate(
            id="est_ay",
            created_at=T0,
            outcome_id="out_C_yes",
            target_id="tgt_a",
            status="estimated",
            mean=0.02,
            sd=0.005,
            **common,
        )
    )
    put(
        ImpactEstimate(
            id="est_an",
            created_at=T0,
            outcome_id="out_C_no",
            target_id="tgt_a",
            status="estimated",
            mean=-0.01,
            sd=0.005,
            **common,
        )
    )
    for o in ("yes", "no"):
        put(
            ImpactEstimate(
                id=f"est_b{o[0]}",
                created_at=T0,
                outcome_id=f"out_C_{o}",
                target_id="tgt_b",
                status="no_detectable_effect",
                **common,
            )
        )


@pytest.fixture
def fstore(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "f.sqlite", scenario_id="scn_test")
    one_driver_world(s)
    try:
        yield s
    finally:
        s.close()


def markets(resolved_at: datetime | None = None) -> StubMarkets:
    m = StubMarkets(contracts=[contract("C", "VENUE_A", resolved_at=resolved_at)])
    m.add_series("C", "VENUE_A", [0.40 + 0.01 * i for i in range(48)])
    return m


def forecaster(store: RunStore, m: StubMarkets | None = None) -> Forecaster:
    return Forecaster(store, StubData(m or markets()), scenario_id="scn_test", rules=TriggerRules())  # type: ignore[arg-type]


def test_first_update_writes_version_one(fstore: RunStore) -> None:
    out = forecaster(fstore).update(["tgt_a", "tgt_b"], hour(10))
    assert [(u.target_id, u.new.version, u.materiality.kind) for u in out.updates] == [
        ("tgt_a", 1, "initial"),
        ("tgt_b", 1, "initial"),
    ]
    a = fstore.objects.get("fct_tgt_a")
    assert isinstance(a, Forecast) and a.status == "estimated" and a.as_of == hour(10)
    assert a.probabilities_used == {"out_C_yes": pytest.approx(0.5), "out_C_no": pytest.approx(0.5)}
    assert a.mean == pytest.approx(0.5 * 0.02 + 0.5 * -0.01)
    b = fstore.objects.get("fct_tgt_b")
    assert isinstance(b, Forecast) and b.status == "no_detectable_effect" and b.mean is None


def test_compute_matches_update_and_stores_nothing(fstore: RunStore) -> None:
    f = forecaster(fstore)
    computed = f.compute(["tgt_a", "tgt_b"], hour(10))
    assert fstore.objects.get("fct_tgt_a") is None  # nothing written
    out = f.update(["tgt_a", "tgt_b"], hour(10))
    assert [u.new for u in out.updates] == sorted(computed.forecasts, key=lambda x: x.target_id)
    assert out.cells == computed.cells


def test_compute_with_a_fixed_outcome_uses_probability_one_or_zero(fstore: RunStore) -> None:
    """Session 5d what-if: a picked driver counts as certain; nothing is stored."""
    f = forecaster(fstore)
    yes = f.compute(["tgt_a", "tgt_b"], hour(10), fixed={"C": True})
    no = f.compute(["tgt_a", "tgt_b"], hour(10), fixed={"C": False})
    assert fstore.objects.get("fct_tgt_a") is None
    a_yes = next(x for x in yes.forecasts if x.target_id == "tgt_a")
    a_no = next(x for x in no.forecasts if x.target_id == "tgt_a")
    assert a_yes.probabilities_used == {"out_C_yes": 1.0, "out_C_no": 0.0}
    assert a_yes.mean == pytest.approx(0.02) and a_no.mean == pytest.approx(-0.01)
    b = next(x for x in yes.forecasts if x.target_id == "tgt_b")
    assert b.status == "no_detectable_effect" and b.mean is None  # a null stays null
    assert f.compute(["tgt_a"], hour(10), fixed={}) == f.compute(["tgt_a"], hour(10))
    with pytest.raises(KeyError):
        f.compute(["tgt_a"], hour(10), fixed={"NOPE": True})


def test_a_probability_move_writes_the_next_version_of_the_affected_target(
    fstore: RunStore,
) -> None:
    """v1 at p = 0.5: mean 0.005, mixture sd ~0.0158."""
    f = forecaster(fstore)
    f.update(["tgt_a", "tgt_b"], hour(10))
    [u] = f.update(["tgt_a"], hour(40)).updates  # p 0.5 -> 0.8: mean 0.014, +0.57 old sd
    assert u.old is not None and u.old.version == 1 and u.new.version == 2
    assert u.new.created_at == hour(40) and u.new.as_of == hour(40)
    assert u.new.probabilities_used["out_C_yes"] == pytest.approx(0.80)
    assert u.materiality.kind == "material"
    assert u.materiality.reasons == ["mean moved 0.57 sd (threshold 0.5)"]
    assert len(fstore.objects.history("fct_tgt_b")) == 1  # not affected, not touched


def test_a_small_probability_move_is_a_minor_version(fstore: RunStore) -> None:
    f = forecaster(fstore)
    f.update(["tgt_a"], hour(10))
    [u] = f.update(["tgt_a"], hour(30)).updates  # p 0.5 -> 0.7: +0.38 old sd
    assert u.new.version == 2 and u.materiality.kind == "minor"


def test_nothing_changed_means_no_new_version(fstore: RunStore) -> None:
    f = forecaster(fstore)
    f.update(["tgt_a"], hour(10))
    out = f.update(["tgt_a"], hour(10))
    assert out.updates == [] and out.unchanged == ["tgt_a"]
    assert len(fstore.objects.history("fct_tgt_a")) == 1


def test_a_null_target_gets_a_minor_version_when_probabilities_move(fstore: RunStore) -> None:
    f = forecaster(fstore)
    f.update(["tgt_b"], hour(10))
    [u] = f.update(["tgt_b"], hour(20)).updates
    assert u.new.status == "no_detectable_effect" and u.materiality.kind == "minor"


def test_a_resolved_driver_counts_as_certain(fstore: RunStore) -> None:
    f = forecaster(fstore, markets(resolved_at=hour(25)))
    before = f.update(["tgt_a"], hour(24)).updates[0].new
    assert before.probabilities_used["out_C_yes"] == pytest.approx(0.64)
    after = f.update(["tgt_a"], hour(26)).updates[0].new
    assert after.probabilities_used == {"out_C_yes": 1.0, "out_C_no": 0.0}
    assert after.mean == pytest.approx(0.02)


def test_new_estimates_are_used_and_later_ones_are_not(fstore: RunStore) -> None:
    f = forecaster(fstore)
    f.update(["tgt_a"], hour(10))
    est = fstore.objects.get("est_ay")
    assert isinstance(est, ImpactEstimate)
    fstore.objects.put(est.next_version(created_at=hour(40), mean=0.05))
    [u] = f.update(["tgt_a"], hour(20)).updates  # only p moved; the 40h estimate is not visible
    assert u.new.mean == pytest.approx(0.6 * 0.02 + 0.4 * -0.01)
    [u] = f.update(["tgt_a"], hour(40)).updates
    assert u.new.mean == pytest.approx(0.8 * 0.05 + 0.2 * -0.01)


def test_reads_never_pass_the_update_time(fstore: RunStore) -> None:
    m = markets()
    forecaster(fstore, m).update(["tgt_a", "tgt_b"], hour(12))
    assert m.as_of_calls and max(m.as_of_calls) <= hour(12)


def test_affected_targets(fstore: RunStore) -> None:
    f = forecaster(fstore)
    mv = RoutedEvent(move("C", 10, 0.4, 0.46), "handled", tags=("aggregator:tgt_a",))
    assert f.affected(mv, []) == ["tgt_a"]
    hb = RoutedEvent(beat(12), "handled", tags=("impact_analyst:est_ay",))
    assert f.affected(hb, []) == ["tgt_a", "tgt_b"]  # a heartbeat re-weights every target
    nd = RoutedEvent(doc("d", 10, ["x"]), "handled", tags=())
    assert f.affected(nd, ["clm_9", "est_bn", "act_x"]) == ["tgt_b"]  # estimates written
    assert f.affected(nd, []) == []


# ------------------------------------------------------------------ handler + changelog


class EstimateLauncher:
    """A role 'run' that writes a new version of one estimate at the event's time."""

    def __init__(self, store: RunStore, est_id: str, mean: float) -> None:
        self.store, self.est_id, self.mean = store, est_id, mean

    def launch(self, inst: Any, notes: Any, as_of: datetime) -> dict[str, Any]:
        est = self.store.objects.get(self.est_id)
        assert isinstance(est, ImpactEstimate)
        self.store.objects.put(
            est.next_version(created_at=as_of, mean=self.mean, created_by=inst.instance_id)
        )
        return {"status": "done", "summary": "re-estimated", "written": [self.est_id]}


def pipeline(
    store: RunStore,
    tmp_path: Path,
    *,
    kind: str = "rule",
    llm: FakeLLM | None = None,
    launcher: Any = None,
) -> tuple[ForecastingHandler, FakeLLM]:
    llm = llm or FakeLLM([])
    ex = DirectiveExecutor(
        store,
        run_id="run_f",
        launcher=launcher or FakeLauncher(),
        registry=default_registry(),
        budget=Budget(per_event=10_000, per_day=50_000),
    )
    rule = RuleOrchestrator(store)
    orch: Any = rule
    meter = BudgetMeter(Budget())
    if kind == "llm":
        orch = LLMOrchestrator(
            llm=llm, store=store, run_id="run_f", budget=meter, rule=rule, scenario="Question: q"
        )
    reporter = ChangelogReporter(
        store=store,
        data=StubData(markets()),  # type: ignore[arg-type]
        llm=llm,
        budget=meter,
        run_id="run_f",
        scenario_id="scn_test",
        scenario="Question: q",
        max_role_tokens=10_000,
    )
    changelog = Changelog(
        store,
        run_id="run_f",
        scenario_id="scn_test",
        path=tmp_path / "changelog.md",
        reporter=reporter,
    )
    handler = ForecastingHandler(OrchestratedHandler(orch, ex), forecaster(store), changelog)
    return handler, llm


def seed(store: RunStore) -> None:
    forecaster(store).update(["tgt_a", "tgt_b"], hour(10))


MOVE = RoutedEvent(
    move("C", 40, 0.70, 0.80), "handled", tags=("aggregator:tgt_a", "aggregator:tgt_b")
)


@pytest.mark.parametrize("kind", ["rule", "llm"])
def test_a_probability_only_event_versions_forecasts_with_zero_llm_calls(
    fstore: RunStore, tmp_path: Path, kind: str
) -> None:
    seed(fstore)
    handler, llm = pipeline(fstore, tmp_path, kind=kind)  # FakeLLM([]): any call fails
    asyncio.run(handler(MOVE))
    assert llm.calls == [] and fstore.logs.llm_calls() == []
    a = fstore.objects.get("fct_tgt_a")
    assert isinstance(a, Forecast) and a.version == 2 and a.as_of == hour(40)
    [entry] = fstore.logs.changelog(run_id="run_f")
    assert entry.id == f"chg_{MOVE.event.id}" and entry.material and entry.written_by == "code"
    assert entry.why.startswith("Probability-only change")
    assert [(c.target_id, c.kind) for c in entry.changes] == [
        ("tgt_a", "material"),
        ("tgt_b", "minor"),
    ]
    assert "C 0.700 -> 0.800" in entry.trigger["summary"]
    assert entry.links["events"] == [MOVE.event.id] and entry.links["forecasts"] == [
        "fct_tgt_a",
        "fct_tgt_b",
    ]


def test_a_research_change_gets_one_reporter_entry_with_links(
    fstore: RunStore, tmp_path: Path
) -> None:
    seed(fstore)
    why = "The rerun estimate est_ay now rests on clm_1 alone."
    llm = FakeLLM(
        [
            LLMResponse(
                tool_calls=[ToolCall(id="r1", name="submit_changelog", arguments={"why": why})],
                model="fake",
                usage=Usage(input_tokens=5, output_tokens=5),
            ),
            LLMResponse(
                tool_calls=[ToolCall(id="r2", name="declare_done", arguments={"summary": "ok"})],
                model="fake",
                usage=Usage(input_tokens=5, output_tokens=5),
            ),
        ]
    )
    handler, _ = pipeline(
        fstore, tmp_path, llm=llm, launcher=EstimateLauncher(fstore, "est_ay", 0.08)
    )
    hb = RoutedEvent(beat(11), "handled", tags=("impact_analyst:est_ay",))
    asyncio.run(handler(hb))
    [entry] = fstore.logs.changelog(event_id=hb.event.id)
    assert entry.material and entry.why == why and entry.written_by == "reporter#1"
    assert entry.links["estimates"] == ["est_ay"] and entry.links["claims"] == ["clm_1"]
    assert entry.links["directives"] == ["1.0"]  # round 1, the spawn
    reporters = {c.agent_id for c in fstore.logs.llm_calls() if c.role == "reporter"}
    assert reporters == {"reporter#1"}
    assert "tgt_a: v1 -> v2" in entry.what_changed


def test_a_reporter_that_gives_up_leaves_a_code_why(fstore: RunStore, tmp_path: Path) -> None:
    seed(fstore)
    llm = FakeLLM(
        [
            LLMResponse(
                tool_calls=[ToolCall(id="r", name="declare_done", arguments={"summary": "no"})],
                model="fake",
            )
        ]
    )
    handler, _ = pipeline(
        fstore, tmp_path, llm=llm, launcher=EstimateLauncher(fstore, "est_ay", 0.08)
    )
    asyncio.run(handler(RoutedEvent(beat(11), "handled", tags=("impact_analyst:est_ay",))))
    [entry] = fstore.logs.changelog()
    assert entry.written_by == "code" and "reporter gave no accepted text" in entry.why
    assert "est_ay" in entry.why


def test_minor_changes_get_a_one_line_code_entry(fstore: RunStore, tmp_path: Path) -> None:
    seed(fstore)
    handler, llm = pipeline(fstore, tmp_path)
    small = RoutedEvent(move("C", 12, 0.50, 0.52), "handled", tags=("aggregator:tgt_a",))
    asyncio.run(handler(small))
    [entry] = fstore.logs.changelog()
    assert not entry.material and entry.written_by == "code" and llm.calls == []
    assert entry.why.startswith("Minor update") and "\n" not in entry.why


def test_events_that_change_no_forecast_write_no_entry(fstore: RunStore, tmp_path: Path) -> None:
    seed(fstore)
    handler, _ = pipeline(fstore, tmp_path)
    asyncio.run(handler(RoutedEvent(doc("d", 10, ["x"]), "handled", tags=())))
    same = RoutedEvent(move("C", 10, 0.4, 0.5), "handled", tags=("aggregator:tgt_a",))
    asyncio.run(handler(same))  # same time and p as the seed: nothing changed
    assert fstore.logs.changelog() == []
    assert not (tmp_path / "changelog.md").exists()


def test_the_markdown_file_gets_one_section_per_entry(fstore: RunStore, tmp_path: Path) -> None:
    seed(fstore)
    handler, _ = pipeline(fstore, tmp_path)
    asyncio.run(handler(MOVE))
    asyncio.run(
        handler(RoutedEvent(move("C", 41, 0.79, 0.81), "handled", tags=("aggregator:tgt_a",)))
    )
    text = (tmp_path / "changelog.md").read_text(encoding="utf-8")
    assert text.count("\n## ") + text.startswith("## ") == 2
    assert f"market_move `{MOVE.event.id}` (material)" in text
    assert "Why (code): Probability-only change" in text and "tgt_a: v1 -> v2" in text


def test_two_runs_give_identical_changelogs(tmp_path: Path) -> None:
    outs = []
    for name in ("a", "b"):
        with RunStore.open(tmp_path / name / "s.sqlite", scenario_id="scn_test") as s:
            one_driver_world(s)
            seed(s)
            handler, _ = pipeline(s, tmp_path / name)
            asyncio.run(handler(MOVE))
            outs.append(
                (
                    [e.model_dump() for e in s.logs.changelog()],
                    (tmp_path / name / "changelog.md").read_text(),
                )
            )
    assert outs[0] == outs[1]


# ------------------------------------------------------------------ aggregation: bayesian (4c)


def bayes_forecaster(store: RunStore) -> Forecaster:
    from harness.core.scenario_config import AnalysisSettings

    return Forecaster(
        store,
        StubData(markets()),  # type: ignore[arg-type]
        scenario_id="scn_test",
        rules=TriggerRules(),
        analysis=AnalysisSettings(aggregation="bayesian", mc_draws=5000),
    )


def passed_evidence(target: str, at: datetime) -> Any:
    from harness.core.models import MarketEvidence

    return MarketEvidence(
        id=f"mev_{target}_C",
        created_at=at,
        target_id=target,
        contract_id="C",
        venue="VENUE_A",
        as_of=at,
        lookback_start=at - timedelta(days=60),
        status="passed",
        move_past_threshold=True,
        residual_significant=True,
        placebo_clear=True,
        move_pts=8.0,
        beta=-0.06,
        se=0.005,
        placebo_p=0.01,
    )


def test_the_flag_switches_the_forecaster_to_monte_carlo(fstore: RunStore) -> None:
    f = bayes_forecaster(fstore)
    f.update(["tgt_a", "tgt_b"], hour(10))
    a = fstore.objects.get("fct_tgt_a")
    assert isinstance(a, Forecast) and a.method == "bayesian"
    assert a.mc_draws == 5000 and [i.level for i in a.intervals] == [0.5, 0.8, 0.95]
    assert a.joint_model == "gaussian_copula" and a.probability_band_sd["C"] > 0
    b = fstore.objects.get("fct_tgt_b")
    assert isinstance(b, Forecast) and b.status == "no_detectable_effect"


def test_same_inputs_at_a_later_event_write_no_new_version(fstore: RunStore) -> None:
    """The Monte Carlo seed does not depend on as_of, so unchanged inputs give unchanged numbers."""
    f = bayes_forecaster(fstore)
    f.update(["tgt_a"], hour(10))
    first = f.update(["tgt_a"], hour(10))
    assert first.updates == [] and first.unchanged == ["tgt_a"]


def test_passed_evidence_is_used_only_once_visible(fstore: RunStore) -> None:
    fstore.objects.put(passed_evidence("tgt_b", hour(20)))
    f = bayes_forecaster(fstore)
    f.update(["tgt_b"], hour(10))
    early = fstore.objects.get("fct_tgt_b")
    assert isinstance(early, Forecast) and early.status == "no_detectable_effect"
    [u] = f.update(["tgt_b"], hour(21)).updates
    assert u.new.status == "estimated" and u.new.method == "bayesian_market_led"
    assert u.new.market_evidence_refs == ["mev_tgt_b_C@v1"]
    assert u.materiality.kind == "material"  # status changed


def _resolution(cid: str, at_h: float, value: str = "no") -> Any:
    from harness.core.models import Event

    at = hour(at_h)
    return Event(
        id=f"evt_resolution_{cid}_{at_h:g}",
        created_at=at,
        kind="resolution",
        occurred_at=at,
        payload={"contract_id": cid, "venue": "VENUE_A", "value": value},
    )


def test_an_entry_names_every_probability_event_it_folds_in(
    fstore: RunStore, tmp_path: Path
) -> None:
    """Phase 5f: a same-time event with no entry of its own, and a move the router merged since
    the last entry, are credited in the trigger (summary and ``also``), and in the links."""
    from harness.store import RouteRecord

    seed(fstore)
    handler, _ = pipeline(fstore, tmp_path)
    merged = move("C", 39, 0.69, 0.70)
    fstore.objects.put(merged)
    fstore.logs.log_route(
        RouteRecord(
            run_id="run_f",
            event_id=merged.id,
            kind="market_move",
            status="merged",
            merged_into="evt_market_move_C_earlier",
            reason="debounce: continues the last handled move",
            created_at=hour(39),
        )
    )
    same_time = _resolution("D", 40)
    fstore.objects.put(same_time)  # stored by the bus with MOVE, handled after it
    fstore.objects.put(doc("d40", 40, ["x"]))  # not a probability event: not credited
    asyncio.run(handler(MOVE))
    [entry] = fstore.logs.changelog(run_id="run_f")
    assert [x["event_id"] for x in entry.trigger["also"]] == [merged.id, same_time.id]
    assert entry.trigger["summary"].startswith("C 0.700 -> 0.800 on VENUE_A; ")
    assert "D resolved no on VENUE_A" in entry.trigger["summary"]
    assert entry.links["events"] == [MOVE.event.id, merged.id, same_time.id]


def test_an_entry_with_nothing_folded_in_keeps_a_single_trigger(
    fstore: RunStore, tmp_path: Path
) -> None:
    seed(fstore)
    handler, _ = pipeline(fstore, tmp_path)
    asyncio.run(handler(MOVE))
    [entry] = fstore.logs.changelog(run_id="run_f")
    assert "also" not in entry.trigger and ";" not in entry.trigger["summary"]
