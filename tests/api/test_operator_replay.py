"""Operator actions inside a replay (phase 5e): the scripted mini replay with a step control that
applies actions through the runner's OperatorApplier at chosen replay-clock times."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from api_run import api_replay

from harness.core.models import Budget, ClaimFlag, Event, Forecast, ImpactEstimate, Verification
from harness.runtime.operator import (
    Applied,
    BudgetChange,
    FlagClaim,
    OperatorApplier,
    RedirectRole,
    WithdrawFlag,
    budget_in_force,
)
from harness.store import RunStore
from harness.verify.accepted import claim_flags, verification_id

AT = datetime(2026, 11, 3, 12, tzinfo=UTC)
LATER = datetime(2026, 11, 4, 0, tzinfo=UTC)
Factory = Callable[[OperatorApplier], Any]


class Ops:
    """A StepControl that applies operator actions at the start of chosen steps."""

    def __init__(self, plan: dict[datetime, list[Factory]]) -> None:
        self.plan = plan
        self.applier: OperatorApplier | None = None
        self.results: list[tuple[datetime, Any, Applied]] = []
        self.seq = 0

    def bind_operator(self, applier: OperatorApplier) -> None:
        self.applier = applier

    async def before_step(self, prev: datetime, now: datetime) -> bool:
        assert self.applier is not None
        for make in self.plan.get(prev, []):
            self.seq += 1
            action = make(self.applier)
            self.results.append((prev, action, await self.applier.apply(self.seq, action, prev)))
        return True

    def after_step(self, now: datetime) -> None:
        pass


def enrg_claim(applier: OperatorApplier) -> str:
    view = applier._store.objects.as_of(AT)
    cited = [
        c for e in view.query(ImpactEstimate) if e.target_id == "tgt_SYN_ENRG" for c in e.claim_ids
    ]
    assert cited, "the mini replay has an ENRG estimate citing a claim by noon"
    return cited[0]


def live_instance(applier: OperatorApplier) -> str:
    live = [i for i in applier._executor.registry.live() if i.role == "stance_researcher"]
    return live[0].instance_id


@pytest.fixture(scope="module")
def replay(tmp_path_factory: pytest.TempPathFactory) -> tuple[Ops, Path]:
    claim: dict[str, str] = {}

    def flag(a: OperatorApplier) -> FlagClaim:
        claim["id"] = enrg_claim(a)
        return FlagClaim(claim_id=claim["id"], reason="the quote is misread")

    ops = Ops(
        {
            AT: [
                lambda a: BudgetChange(per_day=400_000, reason="slow down"),
                lambda a: BudgetChange(per_day=5_000_000, reason="too much"),
                lambda a: RedirectRole(
                    instance_id=live_instance(a),
                    instructions="look at permits only",
                    reason="focus",
                ),
                lambda a: RedirectRole(instance_id="nobody#9", instructions="x", reason="typo"),
                flag,
                lambda a: FlagClaim(claim_id=claim["id"], reason="again"),
            ],
            LATER: [lambda a: WithdrawFlag(claim_id=claim["id"], reason="I misread it myself")],
        }
    )
    run = tmp_path_factory.mktemp("ops") / "ops_run"
    api_replay(run, control=ops)
    return ops, run


def test_each_action_is_applied_or_rejected_with_a_reason(replay: tuple[Ops, Path]) -> None:
    ops, _ = replay
    got = [(type(a).__name__, r.status) for _, a, r in ops.results]
    assert got == [
        ("BudgetChange", "applied"),
        ("BudgetChange", "rejected"),
        ("RedirectRole", "applied"),
        ("RedirectRole", "rejected"),
        ("FlagClaim", "applied"),
        ("FlagClaim", "rejected"),
        ("WithdrawFlag", "applied"),
    ]
    rejected = [r.errors[0] for _, _, r in ops.results if r.status == "rejected"]
    assert "above the scenario's limit" in rejected[0]
    assert "no role instance 'nobody#9'" in rejected[1]
    assert "already flagged" in rejected[2]
    assert all(r.event_id is None for _, _, r in ops.results if r.status == "rejected")


def test_applied_actions_are_user_edit_events_at_their_replay_clock(
    replay: tuple[Ops, Path],
) -> None:
    ops, run = replay
    with RunStore.open(run / "store.sqlite", scenario_id="", readonly=True) as s:
        for at, action, res in ops.results:
            if res.status != "applied":
                continue
            assert res.event_id is not None
            e = s.objects.get(res.event_id)
            assert isinstance(e, Event) and e.kind == "user_edit" and e.created_at == at
            op = e.payload["operator"]
            assert op["by"] == "user" and op["action"] == action.action
            assert e.payload["description"].startswith("Operator ")
            assert s.objects.as_of(at).get(e.id) is not None
            before = s.objects.as_of(datetime(2026, 11, 3, 11, tzinfo=UTC))
            assert before.get(e.id) is None  # not known before its as_of


def test_the_budget_change_is_in_force_and_capped_by_the_scenario(
    replay: tuple[Ops, Path],
) -> None:
    _, run = replay
    with RunStore.open(run / "store.sqlite", scenario_id="", readonly=True) as s:
        scenario = Budget()  # mini_api.yaml leaves per_day at its default
        assert budget_in_force(scenario, s.objects.as_of(AT)).per_day == 400_000
        early = s.objects.as_of(datetime(2026, 11, 3, 11, tzinfo=UTC))
        assert budget_in_force(scenario, early).per_day == scenario.per_day


def test_the_redirect_went_through_the_executor_as_a_user_directive(
    replay: tuple[Ops, Path],
) -> None:
    _, run = replay
    with RunStore.open(run / "store.sqlite", scenario_id="", readonly=True) as s:
        mine = [d for d in s.logs.directives(run_id="ops_run") if d.source == "user"]
        assert [(d.kind, d.status) for d in mine] == [("redirect", "executed")]
        assert mine[0].directive["instructions"] == "look at permits only"
        assert mine[0].created_at == AT


def test_the_flag_holds_estimates_until_it_is_withdrawn(replay: tuple[Ops, Path]) -> None:
    ops, run = replay
    flag_res = next(r for _, a, r in ops.results if isinstance(a, FlagClaim) and r.event_id)
    held = flag_res.details["held"]
    assert held, "the flagged claim is cited by at least one estimate"
    with RunStore.open(run / "store.sqlite", scenario_id="", readonly=True) as s:
        view = s.objects.as_of(AT)
        cid = next(a.claim_id for _, a, _ in ops.results if isinstance(a, FlagClaim))
        assert cid in claim_flags(view)
        for est_id in held:  # marked for re-verification by code
            reviews = [
                v
                for v in view.history(verification_id(est_id))
                if isinstance(v, Verification) and v.event_id == flag_res.event_id
            ]
            assert reviews and reviews[0].outcome == "revise"
            assert reviews[0].gates[0].gate == "operator_flag"
        f = view.get("fct_tgt_SYN_ENRG")
        assert isinstance(f, Forecast)
        # re-weighted at the flag: held (in review; here the proposer's revision still cited
        # the claim, so the panel escalated it to the human queue), never a number
        assert set(held) <= set(f.held_estimates) and f.status == "pending" and f.mean is None
        assert set(f.held_estimates.values()) <= {"in_review", "escalated"}
        flags = s.objects.history(ClaimFlag.id_for(cid))
        assert [x.active for x in flags] == [True, False]  # the withdrawal is a new version
        after = s.objects.as_of(LATER)
        assert claim_flags(after) == {}
        # withdrawn: the estimate's accepted version (from before the flag) counts again
        g = after.get("fct_tgt_SYN_ENRG")
        assert isinstance(g, Forecast) and g.status == "estimated" and g.created_at == LATER
        assert set(held) <= set(g.input_estimate_ids)
