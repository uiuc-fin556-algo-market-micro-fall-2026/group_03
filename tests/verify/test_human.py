"""Human review of escalations (phase 5g): status, the code-gate rule for accept, superseded
versions, and the verdict's review version. The replay path is in tests/api/test_resolve_replay.py.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from verify_samples import OUTCOME, RUN_ID, T0, TARGET, estimate

from harness.core.models import Budget, GateResult, Verification
from harness.runtime.instances import RoleRegistry
from harness.runtime.operator import ResolveEscalation, check_action, describe
from harness.store import EscalationRecord, RunStore
from harness.verify.accepted import accepted_estimates, verification_id
from harness.verify.human import HUMAN_GATE, check_resolution, escalation_state, verdict_review

EST = f"est_impact_analyst-1_{OUTCOME}_{TARGET}"
AT = T0 + timedelta(hours=5)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "s.sqlite", scenario_id="scn_mini_synthetic")
    try:
        yield s
    finally:
        s.close()


def escalate(store: RunStore, *gates: GateResult, version: int = 1) -> EscalationRecord:
    """Estimate ``version`` and an escalated review of it with ``gates``, plus its escalation."""
    est = estimate(store, version=version) if version == 1 else None
    if est is None:
        for v in range(1, version + 1):
            estimate(store, version=v)
    at = T0 + timedelta(hours=version, minutes=10)
    v = Verification(
        id=verification_id(EST),
        created_at=at,
        subject_id=EST,
        subject_version=version,
        subject_kind="estimate",
        target_id=TARGET,
        outcome_id=OUTCOME,
        proposed_by="impact_analyst#1",
        as_of=at,
        event_id="evt_test",
        change="first",
        gates=list(gates),
        outcome="escalated",
        reasons=["why"],
    )
    store.objects.put(v)
    rec = EscalationRecord(
        id=f"esc_{v.id}_v{v.version}_1",
        run_id=RUN_ID,
        event_id="evt_test",
        reason="verifier: why",
        links=[f"{EST}@v{version}", f"{v.id}@v{v.version}"],
        created_at=at,
    )
    store.logs.log_escalation(rec)
    return rec


LLM_FAIL = GateResult(gate="reasoning_review", kind="llm", status="fail", reasons=["chain broken"])
CODE_FAIL = GateResult(gate="rationale_ids", kind="code", status="fail", reasons=["doc_0127"])
FLAGGED = GateResult(gate="overconfidence", kind="code", status="flag", reasons=["too narrow"])
ESCALATION = GateResult(gate="escalation", kind="code", status="fail", reasons=["3 in a row"])


def test_an_open_escalation_with_llm_gates_only_can_be_accepted_or_rejected(
    store: RunStore,
) -> None:
    esc = escalate(store, LLM_FAIL, FLAGGED, ESCALATION)
    st = escalation_state(store.objects.as_of(AT), esc)
    assert st is not None and st.status == "open"
    assert st.code_failures == []  # a flag is not a failure; the escalation gate is not counted
    assert [g.gate for g in st.failed_gates] == ["reasoning_review", "overconfidence", "escalation"]
    assert check_resolution(st, esc.id, "accept") == []
    assert check_resolution(st, esc.id, "reject") == []


def test_a_failed_code_gate_refuses_accept_but_not_reject(store: RunStore) -> None:
    esc = escalate(store, CODE_FAIL, ESCALATION)
    st = escalation_state(store.objects.as_of(AT), esc)
    [err] = check_resolution(st, esc.id, "accept")
    assert "accept refused" in err and "rationale_ids" in err and "only reject" in err
    assert check_resolution(st, esc.id, "reject") == []


def test_operator_check_action_uses_the_escalations_it_is_given(store: RunStore) -> None:
    esc = escalate(store, CODE_FAIL)
    view = store.objects.as_of(AT)

    def check(a: ResolveEscalation, escs: list[EscalationRecord]) -> list[str]:
        b = Budget()
        return check_action(
            a, view=view, registry=RoleRegistry(), scenario=b, current=b, escalations=escs
        )

    accept = ResolveEscalation(escalation_id=esc.id, decision="accept", reason="fine")
    reject = ResolveEscalation(escalation_id=esc.id, decision="reject", reason="wrong")
    assert "accept refused" in check(accept, [esc])[0]
    assert check(reject, [esc]) == []
    assert "no escalation" in check(reject, [])[0]  # not visible at this time
    assert describe(reject) == f"Operator rejected escalation {esc.id}: wrong"


def test_a_newer_version_supersedes_the_escalation(store: RunStore) -> None:
    esc = escalate(store, LLM_FAIL)
    estimate(store, version=2)  # the proposer revised it after the escalation
    st = escalation_state(store.objects.as_of(T0 + timedelta(hours=6)), esc)
    assert st is not None and st.status == "superseded" and st.latest_version == 2
    [err] = check_resolution(st, esc.id, "reject")
    assert "superseded" in err and "nothing left to decide" in err


def test_the_verdict_is_a_new_review_version_and_settles_the_escalation(
    store: RunStore,
) -> None:
    esc = escalate(store, LLM_FAIL, ESCALATION)
    view = store.objects.as_of(AT)
    st = escalation_state(view, esc)
    assert st is not None
    held = accepted_estimates(view, [estimate()])
    assert [e.id for e in held.escalated] == [EST] and held.estimates == []
    v = verdict_review(
        view, st, decision="reject", reason="the chain is broken", esc_id=esc.id,
        event_id="evt_operator_0001", at=AT,
    )  # fmt: skip
    store.objects.put(v)
    later = store.objects.as_of(AT)
    assert (v.version, v.outcome, v.subject_version) == (2, "rejected", 1)
    gate = v.gate(HUMAN_GATE)
    assert gate is not None and gate.status == "fail" and gate.details["operator_marker"]
    assert [g.gate for g in v.gates] == ["reasoning_review", "escalation", HUMAN_GATE]
    st2 = escalation_state(later, esc)
    assert st2 is not None and st2.status == "rejected" and st2.verdict is not None
    assert "already resolved (rejected)" in check_resolution(st2, esc.id, "accept")[0]
    split = accepted_estimates(later, [estimate()])
    assert [e.id for e in split.rejected] == [EST] and split.estimates == []
    # before the verdict's time it is still open (as_of reads)
    assert escalation_state(store.objects.as_of(AT - timedelta(minutes=1)), esc).status == "open"  # type: ignore[union-attr]


def test_a_version_accepted_once_then_rejected_never_reaches_the_forecast(
    store: RunStore,
) -> None:
    """Phase 5g: a version can be accepted, re-reviewed (e.g. after an operator flag) and
    escalated. While escalated it keeps its earlier acceptance (5e behaviour); a person's reject
    takes it out for good."""
    est = estimate(store)
    ok = Verification(
        id=verification_id(EST), created_at=T0 + timedelta(hours=1, minutes=5), subject_id=EST,
        subject_version=1, subject_kind="estimate", target_id=TARGET, outcome_id=OUTCOME,
        as_of=T0 + timedelta(hours=1, minutes=5), change="first", outcome="accepted",
    )  # fmt: skip
    store.objects.put(ok)
    esc = escalate_existing(store, ok)
    view = store.objects.as_of(AT)
    assert [e.id for e in accepted_estimates(view, [est]).estimates] == [EST]
    st = escalation_state(view, esc)
    assert st is not None
    store.objects.put(
        verdict_review(
            view, st, decision="reject", reason="no", esc_id=esc.id, event_id="evt_op", at=AT
        )
    )
    split = accepted_estimates(store.objects.as_of(AT), [est])
    assert split.estimates == [] and [e.id for e in split.rejected] == [EST]


def escalate_existing(store: RunStore, prev: Verification) -> EscalationRecord:
    at = prev.created_at + timedelta(minutes=5)
    v = prev.next_version(created_at=at, as_of=at, gates=[LLM_FAIL], outcome="escalated")
    store.objects.put(v)
    rec = EscalationRecord(
        id=f"esc_{v.id}_v{v.version}_1",
        run_id=RUN_ID,
        event_id="evt_test",
        reason="verifier: why",
        links=[f"{EST}@v1", f"{v.id}@v{v.version}"],
        created_at=at,
    )
    store.logs.log_escalation(rec)
    return rec
