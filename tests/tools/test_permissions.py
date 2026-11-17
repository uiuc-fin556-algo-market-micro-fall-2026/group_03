"""The role -> tool table (design §8 as approved for session 2b)."""

from __future__ import annotations

from harness.tools.permissions import PHASE_2_TOOLS, ROLE_PERMISSIONS

WRITE_TOOLS = {"write_claim", "update_actor_profile", "propose_estimate", "declare_no_effect"}


def test_roles() -> None:
    assert set(ROLE_PERMISSIONS) == {
        "planner",
        "stance_researcher",
        "impact_analyst",
        "reporter",
        "market_attributor",  # phase 4b
        "independent_analyst",  # phase 4d
        "reasoning_reviewer",  # phase 4d
    }


def test_every_permission_names_a_phase_2_tool() -> None:
    for role, tools in ROLE_PERMISSIONS.items():
        assert tools <= set(PHASE_2_TOOLS), (role, sorted(tools - set(PHASE_2_TOOLS)))


def test_every_role_can_finish() -> None:
    # the reasoning reviewer finishes on its verdict (phase 4d: one call per review)
    for role, tools in ROLE_PERMISSIONS.items():
        finish = "submit_verdict" if role == "reasoning_reviewer" else "declare_done"
        assert finish in tools, role


def test_planner_and_reporter_write_nothing() -> None:
    assert not ROLE_PERMISSIONS["planner"] & WRITE_TOOLS
    assert not ROLE_PERMISSIONS["reporter"] & WRITE_TOOLS


def test_only_the_analysts_estimate() -> None:
    for role, tools in ROLE_PERMISSIONS.items():
        holds = bool(tools & {"propose_estimate", "declare_no_effect"})
        assert holds == (role in ("impact_analyst", "independent_analyst")), role


def test_the_independent_analyst_cannot_see_other_work() -> None:
    """Phase 4d: no sibling trail, nothing that reads forecasts, the changelog or the report."""
    tools = ROLE_PERMISSIONS["independent_analyst"]
    assert tools == ROLE_PERMISSIONS["impact_analyst"] - {
        "read_sibling_trail",
        "report_to_orchestrator",
    }
    assert not tools & {"read_sibling_trail", "submit_report", "submit_changelog", "submit_verdict"}


def test_only_the_reviewer_gives_verdicts() -> None:
    for role, tools in ROLE_PERMISSIONS.items():
        assert ("submit_verdict" in tools) == (role == "reasoning_reviewer"), role


def test_stance_researcher_builds_profiles_from_sources() -> None:
    tools = ROLE_PERMISSIONS["stance_researcher"]
    assert {"news_feed_query", "fetch_page", "write_claim", "update_actor_profile"} <= tools
    assert not tools & {"get_price_history", "read_sibling_trail"}


def test_impact_analyst_can_check_price_refs_and_quote_documents() -> None:
    tools = ROLE_PERMISSIONS["impact_analyst"]
    assert {"get_price_history", "fetch_page", "read_sibling_trail", "analog_search"} <= tools
    assert "update_actor_profile" not in tools


def test_exact_table() -> None:
    """The approved table, spelled out, so any change to it is a visible test change."""
    expected = {
        "planner": {
            "web_search",
            "news_feed_query",
            "search_markets",
            "get_market_snapshot",
            "company_lookup",
            "submit_plan",
            "declare_done",
        },
        "stance_researcher": {
            "news_feed_query",
            "web_search",
            "fetch_page",
            "filings_search",
            "voting_record",
            "write_claim",
            "query_claims",
            "update_actor_profile",
            "report_to_orchestrator",
            "declare_done",
        },
        "impact_analyst": {
            "analog_search",
            "event_study",  # phase 4a
            "query_claims",
            "write_claim",
            "fetch_page",
            "read_sibling_trail",
            "get_price_history",
            "get_factor_returns",
            "company_lookup",
            "propose_estimate",
            "declare_no_effect",
            "report_to_orchestrator",
            "declare_done",
        },
        "market_attributor": {
            "get_price_history",
            "get_factor_returns",
            "get_market_history",
            "factor_regression",
            "placebo_test",
            "bootstrap_ci",
            "query_claims",
            "write_market_claim",
            "report_to_orchestrator",
            "declare_done",
        },
        "reporter": {
            "query_claims",
            "read_sibling_trail",
            "submit_report",
            "submit_changelog",  # phase 3d
            "declare_done",
        },
        "independent_analyst": {  # phase 4d
            "analog_search",
            "event_study",
            "query_claims",
            "write_claim",
            "fetch_page",
            "get_price_history",
            "get_factor_returns",
            "company_lookup",
            "propose_estimate",
            "declare_no_effect",
            "declare_done",
        },
        "reasoning_reviewer": {"query_claims", "submit_verdict"},  # phase 4d
    }
    assert expected == ROLE_PERMISSIONS


def test_only_the_planner_submits_a_plan() -> None:
    for role, tools in ROLE_PERMISSIONS.items():
        assert ("submit_plan" in tools) == (role == "planner"), role
