"""Directive schema (phase-3.md §3c; design §8): one model per kind, each with a short reason."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from harness.runtime.directives import (
    DIRECTIVE_KINDS,
    NEVER_GRANTABLE,
    Broadcast,
    Escalate,
    Extend,
    Fire,
    GrantTool,
    Noop,
    Redirect,
    Rerun,
    RevokeTool,
    Spawn,
    directive_list_schema,
    parse_directives,
)

GOOD: list[dict[str, object]] = [
    {"kind": "spawn", "role": "stance_researcher", "actor_id": "act_a", "reason": "new doc"},
    {
        "kind": "spawn",
        "role": "impact_analyst",
        "outcome_id": "out_x",
        "target_ids": ["tgt_a", "tgt_b"],
        "reason": "r",
    },
    {"kind": "spawn", "role": "planner", "notes": "user edit", "reason": "r"},
    {"kind": "fire", "instance_id": "stance_researcher#1", "reason": "done"},
    {"kind": "extend", "instance_id": "impact_analyst#2", "tokens": 5000, "reason": "r"},
    {
        "kind": "redirect",
        "instance_id": "impact_analyst#2",
        "instructions": "look at X",
        "reason": "r",
    },
    {"kind": "broadcast", "message": "focus on the debate", "reason": "r"},
    {"kind": "grant_tool", "instance_id": "impact_analyst#2", "tool": "web_search", "reason": "r"},
    {"kind": "revoke_tool", "instance_id": "impact_analyst#2", "tool": "fetch_page", "reason": "r"},
    {"kind": "rerun", "instance_id": "impact_analyst#2", "reason": "r"},
    {"kind": "rerun", "estimate_id": "est_x", "notes": "stale", "reason": "r"},
    {"kind": "escalate", "links": ["clm_1"], "reason": "conflicting claims"},
    {"kind": "noop", "reason": "probability only"},
]
TYPES = [
    Spawn,
    Spawn,
    Spawn,
    Fire,
    Extend,
    Redirect,
    Broadcast,
    GrantTool,
    RevokeTool,
    Rerun,
    Rerun,
    Escalate,
    Noop,
]


def test_every_kind_parses_into_its_own_model() -> None:
    parsed = parse_directives(json.dumps(GOOD))
    assert [type(d) for d in parsed] == TYPES
    assert {d.kind for d in parsed} == set(DIRECTIVE_KINDS)
    assert len(DIRECTIVE_KINDS) == 10
    assert parse_directives(GOOD) == parsed  # a Python list works too
    again = parse_directives(json.dumps([d.model_dump(exclude_none=True) for d in parsed]))
    assert again == parsed


@pytest.mark.parametrize("item", GOOD, ids=lambda d: str(d["kind"]))
def test_reason_is_required_and_not_blank(item: dict[str, object]) -> None:
    without = {k: v for k, v in item.items() if k != "reason"}
    with pytest.raises(ValidationError, match="reason"):
        parse_directives([without])
    with pytest.raises(ValidationError, match="reason"):
        parse_directives([{**item, "reason": "   "}])
    with pytest.raises(ValidationError, match="reason"):
        parse_directives([{**item, "reason": "x" * 501}])


@pytest.mark.parametrize(
    "item",
    [
        {"kind": "explode", "reason": "r"},  # unknown kind
        {"kind": "noop", "reason": "r", "extra": 1},  # unknown field
        {"kind": "spawn", "role": "reporter", "reason": "r"},  # not spawnable in 3c
        {"kind": "spawn", "role": "stance_researcher", "reason": "r"},  # no actor
        {
            "kind": "spawn",
            "role": "stance_researcher",
            "actor_id": "act_a",
            "outcome_id": "o",
            "reason": "r",
        },
        {"kind": "spawn", "role": "impact_analyst", "outcome_id": "o", "reason": "r"},  # no targets
        {
            "kind": "spawn",
            "role": "impact_analyst",
            "target_ids": ["t"],
            "reason": "r",
        },  # no outcome
        {"kind": "spawn", "role": "planner", "actor_id": "act_a", "reason": "r"},
        {"kind": "extend", "instance_id": "a#1", "tokens": 0, "reason": "r"},
        {"kind": "rerun", "reason": "r"},  # neither target
        {"kind": "rerun", "instance_id": "a#1", "estimate_id": "est_x", "reason": "r"},  # both
        {"kind": "grant_tool", "instance_id": "a#1", "tool": "", "reason": "r"},
        {"kind": "redirect", "instance_id": "a#1", "instructions": " ", "reason": "r"},
        {"kind": "fire", "reason": "r"},
    ],
    ids=lambda d: json.dumps(d)[:60],
)
def test_bad_directives_are_rejected_by_the_schema(item: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        parse_directives([item])


def test_parse_rejects_a_non_list() -> None:
    with pytest.raises(ValidationError):
        parse_directives(json.dumps({"kind": "noop", "reason": "r"}))


def test_never_grantable_is_the_role_exclusive_outputs() -> None:
    assert (
        frozenset(
            {
                "submit_plan",
                "submit_report",
                "submit_changelog",
                "submit_directives",
                "write_market_claim",
                "submit_verdict",  # phase 4d
            }
        )
        == NEVER_GRANTABLE
    )


def test_the_list_schema_names_every_kind() -> None:
    schema = directive_list_schema()
    assert schema["type"] == "object" and schema["required"] == ["directives"]
    text = json.dumps(schema)
    for kind in DIRECTIVE_KINDS:
        assert f'"{kind}"' in text


@pytest.mark.parametrize(
    ("item", "ok"),
    [
        ({"kind": "spawn", "role": "market_attributor", "contract_id": "C", "reason": "r"}, True),
        ({"kind": "spawn", "role": "market_attributor", "reason": "r"}, False),
        (
            {
                "kind": "spawn",
                "role": "market_attributor",
                "contract_id": "C",
                "actor_id": "act_a",
                "reason": "r",
            },
            False,
        ),
        (
            {
                "kind": "spawn",
                "role": "stance_researcher",
                "actor_id": "act_a",
                "contract_id": "C",
                "reason": "r",
            },
            False,
        ),
    ],
)
def test_attributor_scope_is_one_driver(item: dict[str, object], ok: bool) -> None:
    if ok:
        [d] = parse_directives([item])
        assert isinstance(d, Spawn) and d.contract_id == "C"
    else:
        with pytest.raises(ValidationError):
            parse_directives([item])
