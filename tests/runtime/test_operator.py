"""Operator action shapes and budget rules (phase 5e). The state checks run in a replay in
tests/api/test_operator_replay.py; the worker path in test_worker_operator.py."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from harness.core.models import Budget, Event
from harness.runtime.instances import RoleRegistry
from harness.runtime.operator import (
    MAX_INSTRUCTIONS,
    BudgetChange,
    budget_in_force,
    check_action,
    describe,
    parse_action,
)
from harness.store import RunStore

T = datetime(2026, 11, 3, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    "body",
    [
        {"action": "budget", "reason": "r"},  # no value
        {"action": "budget", "per_day": 0, "reason": "r"},
        {"action": "budget", "per_day": 10, "reason": " "},  # a reason is required
        {
            "action": "redirect",
            "instance_id": "a#1",
            "instructions": "x" * (MAX_INSTRUCTIONS + 1),
            "reason": "r",
        },
        {"action": "redirect", "instance_id": "a#1", "instructions": "", "reason": "r"},
        {"action": "grant_tool", "instance_id": "a#1", "tool": "submit_plan", "reason": "r"},
        {"action": "flag_claim", "claim_id": "clm_x", "reason": "r", "extra": 1},
    ],
)
def test_malformed_actions_are_refused(body: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(ValidationError):
        parse_action(body)


def _check(a: BudgetChange, tmp_path: Path) -> list[str]:
    scenario = Budget()
    with RunStore.open(tmp_path / "s.sqlite", scenario_id="scn") as s:
        return check_action(
            a,
            view=s.objects.as_of(T),
            registry=RoleRegistry(),
            scenario=scenario,
            current=scenario,
        )


def test_a_budget_may_go_down_or_back_up_but_never_past_the_scenario(tmp_path: Path) -> None:
    b = Budget()  # per_day 1,000,000; per_event 50,000; calls 300 / 20
    assert _check(BudgetChange(per_day=400_000, reason="r"), tmp_path) == []
    assert _check(BudgetChange(per_day=b.per_day, reason="r"), tmp_path) == []
    [err] = _check(BudgetChange(per_day=b.per_day + 1, reason="r"), tmp_path)
    assert "above the scenario's limit of 1000000 tokens" in err
    [err] = _check(BudgetChange(per_day=b.per_event - 1, reason="r"), tmp_path)
    assert "below the per-event cap" in err
    [err] = _check(BudgetChange(max_llm_calls_per_day=301, reason="r"), tmp_path)
    assert "max_llm_calls_per_day" in err
    assert _check(BudgetChange(max_llm_calls_per_day=20, reason="r"), tmp_path) == []


def test_the_budget_in_force_applies_the_recorded_changes_in_order(tmp_path: Path) -> None:
    with RunStore.open(tmp_path / "s.sqlite", scenario_id="scn") as s:
        for seq, (h, per_day) in enumerate([(8, 400_000), (10, 600_000)], start=1):
            at = T.replace(hour=h)
            s.objects.put(
                Event(
                    id=f"evt_operator_{seq:04d}",
                    created_at=at,
                    kind="user_edit",
                    occurred_at=at,
                    payload={"operator": {"seq": seq, "action": "budget", "per_day": per_day}},
                )
            )
        assert budget_in_force(Budget(), s.objects.as_of(T.replace(hour=7))).per_day == 1_000_000
        assert budget_in_force(Budget(), s.objects.as_of(T.replace(hour=9))).per_day == 400_000
        assert budget_in_force(Budget(), s.objects.as_of(T)).per_day == 600_000


def test_descriptions_say_what_the_operator_did() -> None:
    assert describe(parse_action({"action": "budget", "per_day": 400000, "reason": "r"})) == (
        "Operator set the per-day budget to 400,000 tokens"
    )
    d = describe(parse_action({"action": "withdraw_flag", "claim_id": "clm_x", "reason": "oops"}))
    assert d == "Operator withdrew the flag on clm_x: oops"
