"""Resolving escalations inside a replay (phase 5g): the scripted mini replay escalates
``est_impact_analyst-4_out_SENATE_D_no_tgt_SYN_ENRG`` v3 at 2026-11-04T08:00Z (overconfidence
flagged three reviews in a row). An operator then accepts it, or rejects it, at 09:00 through the
runner's OperatorApplier, as the worker would.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from api_run import api_replay
from test_operator_replay import Ops

from harness.core.models import Event, Forecast, Verification
from harness.runtime.operator import ResolveEscalation
from harness.store import RunStore
from harness.verify.human import HUMAN_GATE, escalation_state

AT = datetime(2026, 11, 4, 9, tzinfo=UTC)
SUBJECT = "est_impact_analyst-4_out_SENATE_D_no_tgt_SYN_ENRG"
TARGET = "tgt_SYN_ENRG"


def esc_id(applier: object) -> str:
    [esc] = applier._store.logs.escalations()  # type: ignore[attr-defined]
    return str(esc.id)


def run_with(tmp: Path, decision: str) -> tuple[Ops, Path]:
    def resolve(a: object) -> ResolveEscalation:
        return ResolveEscalation(escalation_id=esc_id(a), decision=decision, reason="checked it")  # type: ignore[arg-type]

    def again(a: object) -> ResolveEscalation:
        return ResolveEscalation(escalation_id=esc_id(a), decision="reject", reason="twice")

    ops = Ops({AT: [resolve, again]})
    run = tmp / "run"
    api_replay(run, control=ops)
    return ops, run


@pytest.fixture(scope="module")
def accepted(tmp_path_factory: pytest.TempPathFactory) -> tuple[Ops, Path]:
    return run_with(tmp_path_factory.mktemp("acc"), "accept")


@pytest.fixture(scope="module")
def rejected(tmp_path_factory: pytest.TempPathFactory) -> tuple[Ops, Path]:
    return run_with(tmp_path_factory.mktemp("rej"), "reject")


def open_store(run: Path) -> RunStore:
    return RunStore.open(run / "store.sqlite", scenario_id="scn_mini_api", readonly=True)


def enrg_at(store: RunStore, t: datetime) -> Forecast:
    f = store.objects.as_of(t).get(f"fct_{TARGET}")
    assert isinstance(f, Forecast)
    return f


def test_the_first_verdict_is_applied_and_a_second_is_refused(accepted: tuple[Ops, Path]) -> None:
    ops, _ = accepted
    [(t1, _, first), (_, _, second)] = ops.results
    assert t1 == AT and first.status == "applied" and first.event_id == "evt_operator_0001"
    assert first.details["outcome"] == "accepted" and first.details["subject"] == f"{SUBJECT}@v3"
    assert second.status == "rejected" and "already resolved (accepted)" in second.errors[0]


def test_accept_writes_a_human_review_and_the_forecast_takes_the_version(
    accepted: tuple[Ops, Path],
) -> None:
    _, run = accepted
    with open_store(run) as s:
        before, after = (
            s.objects.as_of(datetime(2026, 11, 4, 8, 30, tzinfo=UTC)),
            s.objects.as_of(AT),
        )
        v = after.get(f"ver_{SUBJECT}")
        assert isinstance(v, Verification)
        assert (v.outcome, v.subject_version, v.created_at) == ("accepted", 3, AT)
        gate = v.gate(HUMAN_GATE)
        assert gate is not None and gate.kind == "human" and gate.status == "pass"
        assert gate.details["by"] == "user" and gate.reasons == ["checked it"]
        assert v.gate("overconfidence") is not None  # the escalated review's gates are kept
        held_before = enrg_at(s, datetime(2026, 11, 4, 8, 30, tzinfo=UTC)).held_estimates
        assert held_before.get(SUBJECT) == "escalated"
        f = enrg_at(s, AT)
        assert SUBJECT not in f.held_estimates and f.created_at == AT
        [esc] = s.logs.escalations()
        assert escalation_state(s.objects.as_of(AT), esc).status == "accepted"  # type: ignore[union-attr]
        assert escalation_state(before, esc).status == "open"  # type: ignore[union-attr]


def test_a_verdict_is_a_user_edit_answered_in_code(accepted: tuple[Ops, Path]) -> None:
    _, run = accepted
    with open_store(run) as s:
        ev = s.objects.get("evt_operator_0001")
        assert isinstance(ev, Event) and ev.kind == "user_edit" and ev.created_at == AT
        op = ev.payload["operator"]
        assert (op["action"], op["decision"], op["by"]) == ("resolve_escalation", "accept", "user")
        assert ev.payload["targets"] == [TARGET]
        recs = s.logs.directives(event_id=ev.id)
        assert [(r.kind, r.source) for r in recs] == [("noop", "rule")]  # no role woke
        assert not [c for c in s.logs.llm_calls() if c.event_id == ev.id]


def test_reject_keeps_the_version_out_for_good(rejected: tuple[Ops, Path]) -> None:
    ops, run = rejected
    [(_, _, first), (_, _, second)] = ops.results
    assert first.status == "applied" and first.details["outcome"] == "rejected"
    assert "already resolved (rejected)" in second.errors[0]
    with open_store(run) as s:
        v = s.objects.as_of(AT).get(f"ver_{SUBJECT}")
        assert isinstance(v, Verification) and v.outcome == "rejected"
        assert v.gate(HUMAN_GATE).status == "fail"  # type: ignore[union-attr]
        f = enrg_at(s, AT)
        assert f.held_estimates.get(SUBJECT) == "rejected"
        # no later review sends it round again: the rejected version stays final
        later = [r for r in s.objects.history(f"ver_{SUBJECT}") if r.created_at > AT]
        assert all(isinstance(r, Verification) and r.subject_version != 3 for r in later)
