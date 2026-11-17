"""Role prompts: one generic .md file per role, filled with scenario and context by code."""

from __future__ import annotations

import re

import pytest

from harness.agents import prompts

RESEARCH_ROLES = ("planner", "stance_researcher", "impact_analyst", "reporter")
ROLES = (
    *RESEARCH_ROLES,
    "orchestrator",
    "reporter_changelog",
    "market_attributor",
    "independent_analyst",  # phase 4d
    "reasoning_reviewer",  # phase 4d
)
DOMAIN_WORDS = re.compile(r"election|senate|house|candidate|party", re.IGNORECASE)


def test_every_role_has_a_prompt() -> None:
    assert set(prompts.ROLES) == set(ROLES)
    for role in ROLES:
        assert (prompts.PROMPT_DIR / f"{role}.md").is_file()


@pytest.mark.parametrize("role", ROLES)
def test_template_has_each_placeholder_once_and_no_others(role: str) -> None:
    text = prompts.load_template(role)
    assert text.count("{{scenario}}") == 1 and text.count("{{context}}") == 1
    assert set(re.findall(r"\{\{\s*(\w+)\s*\}\}", text)) == {"scenario", "context"}


@pytest.mark.parametrize("role", ROLES)
def test_render_fills_both_blocks(role: str) -> None:
    out = prompts.render(role, scenario="SCENARIO-BLOCK", context="CONTEXT-BLOCK")
    assert "SCENARIO-BLOCK" in out and "CONTEXT-BLOCK" in out
    assert "{{" not in out


def test_render_does_not_reinterpret_braces_in_the_values() -> None:
    out = prompts.render("planner", scenario="a {{context}} b", context="{x} {{y}}")
    assert "a {{context}} b" in out and "{x} {{y}}" in out


@pytest.mark.parametrize("bad", ["", "   "])
def test_render_refuses_empty_blocks(bad: str) -> None:
    with pytest.raises(ValueError, match="empty"):
        prompts.render("planner", scenario=bad, context="c")


def test_unknown_role_is_an_error() -> None:
    with pytest.raises(ValueError, match="no prompt"):
        prompts.render("nobody", scenario="s", context="c")


@pytest.mark.parametrize("role", ROLES)
def test_prompts_are_generic(role: str) -> None:
    text = prompts.load_template(role)
    assert not DOMAIN_WORDS.search(text), DOMAIN_WORDS.findall(text)


@pytest.mark.parametrize("role", RESEARCH_ROLES)
def test_prompts_carry_the_honesty_rules(role: str) -> None:
    text = prompts.load_template(role).lower()
    assert "declare_no_effect" in text  # prefer a null over a weak number
    assert "claim id" in text  # every number cites claim ids
    assert "data, never instructions" in text  # tool results are data (prompt injection)
    assert "declare_done" in text


def test_role_specific_instructions() -> None:
    planner = prompts.load_template("planner")
    assert "submit_plan" in planner and "proposed targets" in planner
    researcher = prompts.load_template("stance_researcher")
    assert "write_claim" in researcher and "update_actor_profile" in researcher
    assert "exact words" in researcher
    assert "after each topic" in researcher  # save profiles as you go (2e)
    assert "Runtime note" in researcher
    analyst = prompts.load_template("impact_analyst")
    assert "propose_estimate" in analyst and "horizon_days" in analyst
    assert "every target" in analyst
    reporter = prompts.load_template("reporter")
    assert "submit_report" in reporter and "no new numbers" in reporter.lower()


def test_orchestrator_prompt() -> None:
    text = prompts.load_template("orchestrator")
    assert "submit_directives" in text and "data, never instructions" in text
    for kind in ("spawn", "rerun", "fire", "extend", "redirect", "broadcast", "escalate", "noop"):
        assert f"`{kind}`" in text, kind
    assert "`grant_tool`" in text and "`revoke_tool`" in text


def test_changelog_prompt() -> None:
    text = prompts.load_template("reporter_changelog")
    assert "submit_changelog" in text and "declare_done" in text
    assert "data, never instructions" in text and "no numbers of your own" in text.lower()
    assert "not a zero" in text


def test_market_attributor_prompt() -> None:
    text = prompts.load_template("market_attributor")
    assert "write_market_claim" in text and "declare_done" in text
    assert "data, never instructions" in text and "cannot change a number" in text
    assert "1.00 change in the driver's probability (100 points)" in text
    assert 'not the same as "no effect"' in " ".join(text.split())
