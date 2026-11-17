"""Forecast versioning (phase-3.md §3d): material-change rules and the code re-weighting."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from statistics import NormalDist
from typing import Any

import pytest
from runtime_samples import T0, StubData, StubMarkets, beat, contract, doc, hour, move

from harness.core.models import (
    Claim,
    DriverMarket,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    Outcome,
    TriggerRules,
)
from harness.runtime.forecasting import Forecaster, material_change
from harness.runtime.router import RoutedEvent
from harness.store import RunStore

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
