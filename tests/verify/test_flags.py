"""Operator flags on claims (phase 5e): flagged citations are held out of the forecast, at any
version and with verification on or off; the ``operator_flag`` gate fails them; a withdrawn flag
releases them. A cell left with no usable estimate shows a status, never a number."""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from pathlib import Path

from verify_samples import AS_OF, OUTCOME, SCENARIO_ID, T0, TARGET, estimate

from harness.core.models import Claim, ClaimFlag, ImpactEstimate, ImpactTarget, Verification
from harness.quant.aggregate import Driver, aggregate
from harness.store import RunStore
from harness.verify import gates as g
from harness.verify.accepted import (
    claim_flags,
    hold_flagged,
    verification_id,
    verified_inputs,
)

C1, C2, C3 = (f"clm_stance_researcher-1_{i:03d}" for i in (1, 2, 3))
FLAG_AT = T0 + timedelta(hours=3)


def accept(store: RunStore, est: ImpactEstimate) -> None:
    vid = verification_id(est.id)
    prev = store.objects.get(vid)
    fields = dict(
        subject_id=est.id,
        subject_version=est.version,
        subject_kind="estimate",
        target_id=est.target_id,
        outcome_id=est.outcome_id,
        as_of=est.created_at,
        created_at=est.created_at,
        change="first",
        outcome="accepted",
    )
    if isinstance(prev, Verification):
        store.objects.put(prev.next_version(**fields))
    else:
        store.objects.put(Verification(id=vid, **fields))  # type: ignore[arg-type]


def flag(store: RunStore, claim_id: str, *, active: bool = True, at=FLAG_AT) -> ClaimFlag:  # type: ignore[no-untyped-def]
    fid = ClaimFlag.id_for(claim_id)
    prev = store.objects.get(fid)
    if isinstance(prev, ClaimFlag):
        f = prev.next_version(created_at=at, active=active, reason="withdrawn by the operator")
    else:
        f = ClaimFlag(id=fid, created_at=at, claim_id=claim_id, reason="the quote is misread")
    store.objects.put(f)
    return f


def latest(store: RunStore, at=AS_OF) -> tuple[list[ImpactEstimate], list]:  # type: ignore[no-untyped-def]
    view = store.objects.as_of(at)
    return hold_flagged(view, *verified_inputs(view, view.query(ImpactEstimate)))


def test_a_flagged_citation_is_held_in_review_until_the_flag_is_withdrawn(
    store: RunStore, claims: list[Claim]
) -> None:
    est = estimate(store, claim_ids=[C1, C2])
    accept(store, est)
    assert [e.id for e in latest(store)[0]] == [est.id]
    flag(store, C1)
    kept, held = latest(store)
    assert kept == [] and [(h.estimate_id, h.state) for h in held] == [(est.id, "in_review")]
    before = store.objects.as_of(FLAG_AT - timedelta(minutes=1))
    assert claim_flags(before) == {}  # nothing from after as_of: the flag is not known yet
    flag(store, C1, active=False, at=FLAG_AT + timedelta(hours=1))
    assert [e.id for e in latest(store)[0]] == [est.id]
    assert claim_flags(store.objects.as_of(AS_OF)) == {}
    assert len(store.objects.history(ClaimFlag.id_for(C1))) == 2  # the withdrawal is a version


def test_an_older_accepted_version_citing_the_claim_is_held_too(
    store: RunStore, claims: list[Claim]
) -> None:
    v1 = estimate(store, claim_ids=[C1, C2])
    accept(store, v1)
    estimate(store, version=2, claim_ids=[C2, C3], rationale=f"{C2} and {C3}")  # in review
    kept, held = latest(store)
    assert [(e.id, e.version) for e in kept] == [(v1.id, 1)]  # verification keeps v1 meanwhile
    flag(store, C1)
    kept, held = latest(store)
    assert kept == []  # v1 cites the flagged claim: it no longer stands in
    assert [(h.estimate_id, h.state) for h in held] == [(v1.id, "in_review")]  # listed once


def test_flags_apply_without_verification(store: RunStore, claims: list[Claim]) -> None:
    est = estimate(store, claim_ids=[C1])
    flag(store, C1)
    view = store.objects.as_of(AS_OF)
    kept, held = hold_flagged(view, view.query(ImpactEstimate))
    assert kept == [] and held[0].estimate_id == est.id


def test_the_operator_flag_gate(store: RunStore, claims: list[Claim]) -> None:
    est = estimate(store, claim_ids=[C1, C2])
    assert g.operator_flag(store.objects.as_of(AS_OF), est).status == "pass"
    flag(store, C2)
    r = g.operator_flag(store.objects.as_of(AS_OF), est)
    assert r.status == "fail" and r.gate == "operator_flag"
    assert C2 in r.reasons[0] and "the quote is misread" in r.reasons[0]


def _cell(store: RunStore):  # type: ignore[no-untyped-def]
    view = store.objects.as_of(AS_OF)
    kept, held = hold_flagged(view, view.query(ImpactEstimate))
    target = view.get(TARGET)
    assert isinstance(target, ImpactTarget)
    agg = aggregate(
        scenario_id=SCENARIO_ID,
        as_of=AS_OF,
        targets=[target],
        drivers=[Driver("SENATE_D", OUTCOME, "out_SENATE_D_no")],
        probabilities={"SENATE_D": 0.5},
        estimates=kept,
        claims={c.id: c for c in view.query(Claim)},
        held=held,
    )
    return agg.cells[(OUTCOME, TARGET)], agg.forecasts[0]


def test_a_cell_left_without_a_usable_estimate_shows_in_review_not_zero(
    store: RunStore, claims: list[Claim]
) -> None:
    estimate(store, claim_ids=[C1])
    flag(store, C1)
    cell, forecast = _cell(store)
    assert cell.status == "pending" and cell.mean is None and cell.sd is None
    assert cell.note == "in review" and list(cell.held.values()) == ["in_review"]
    assert forecast.mean is None and forecast.status != "estimated"
    assert forecast.held_estimates == {f"est_impact_analyst-1_{OUTCOME}_{TARGET}": "in_review"}


def test_a_cell_whose_other_estimates_are_null_shows_no_detectable_effect(
    store: RunStore, claims: list[Claim]
) -> None:
    estimate(store, claim_ids=[C1])
    estimate(
        store,
        id=f"est_impact_analyst-2_{OUTCOME}_{TARGET}",
        status="no_detectable_effect",
        claim_ids=[C2],
        rationale=f"{C2}: no effect",
        created_by="impact_analyst#2",
    )
    flag(store, C1)
    cell, _ = _cell(store)
    assert cell.status == "no_detectable_effect" and cell.mean is None


def test_a_store_from_before_flags_has_none(tmp_path: Path) -> None:
    path = tmp_path / "old" / "store.sqlite"
    RunStore.open(path, scenario_id=SCENARIO_ID).close()
    with sqlite3.connect(path) as db:
        for (name,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'view' AND name LIKE 'claim_flags%'"
        ).fetchall():
            db.execute(f"DROP VIEW {name}")
        db.execute("DROP TABLE claim_flags")
    with RunStore.open(path, scenario_id=SCENARIO_ID, readonly=True) as s:
        assert claim_flags(s.objects.as_of(AS_OF)) == {}


def test_the_flag_marker_does_not_count_as_a_review_in_a_gate_streak() -> None:
    from harness.core.models import GateResult
    from harness.verify.panel import same_gate_streak

    def review(*gates: GateResult) -> Verification:
        return Verification(
            id="ver_x",
            created_at=AS_OF,
            subject_id="est_x",
            subject_version=1,
            subject_kind="estimate",
            target_id=TARGET,
            as_of=AS_OF,
            change="first",
            gates=list(gates),
            outcome="revise",
        )

    fail = GateResult(gate="operator_flag", kind="code", status="fail")
    marker = GateResult(
        gate="operator_flag", kind="code", status="fail", details={"operator_marker": True}
    )
    assert same_gate_streak([review(marker), review(fail)], [fail]) == {"operator_flag": 2}
    assert same_gate_streak([review(fail), review(fail)], [fail]) == {"operator_flag": 3}
