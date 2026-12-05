"""Per-role tool permissions (docs/design.md §8, mapped to concrete phase-2 tools).

Design §8 names capabilities, not tools; this table is that mapping, approved in session 2b.
ASSUMPTION: the impact analyst also holds the price tools, ``fetch_page`` and ``company_lookup``
(beyond §8), so a price-data reference can be checked and a document quoted. The planner holds
no write tools: its plan comes back through ``submit_plan`` (validated, stores nothing) and
runtime code stores it (2c). See docs/decisions.md "Tool layer: permissions".
Phase 3 adds grant/revoke. Phase 4a: the impact analyst gets ``event_study``; ``factor_regression``,
``placebo_test`` and ``bootstrap_ci`` go to the market attributor in 4b (grantable until then).
Phase 4d adds the verifier roles ``independent_analyst`` and ``reasoning_reviewer``.
"""

from __future__ import annotations

PHASE_2_TOOLS: tuple[str, ...] = (
    # market data
    "get_market_snapshot",
    "get_market_history",
    "search_markets",
    # target data
    "get_price_history",
    "get_factor_returns",
    "company_lookup",
    # research
    "news_feed_query",
    "web_search",
    "fetch_page",
    "filings_search",
    "voting_record",
    # analysis: analog_search (2b); the rest in phase 4a (permissions: below and 4b)
    "analog_search",
    "factor_regression",
    "event_study",
    "placebo_test",
    "bootstrap_ci",
    # knowledge
    "write_claim",
    "write_market_claim",  # phase 4b: the attributor's claims on market evidence
    "query_claims",
    "update_actor_profile",
    "read_sibling_trail",
    # planning (2c), reporting (2d) and the changelog (3d)
    "submit_plan",
    "submit_report",
    "submit_changelog",
    # verification (4d)
    "submit_verdict",
    # control
    "propose_estimate",
    "propose_exposure_estimate",  # 7c v2: granted only when research.exposure_reasoning is on
    "declare_no_effect",
    "declare_done",
    "report_to_orchestrator",
)

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "planner": frozenset(
        {
            "web_search",
            "news_feed_query",
            "search_markets",
            "get_market_snapshot",
            "company_lookup",
            "submit_plan",
            "declare_done",
        }
    ),
    "stance_researcher": frozenset(
        {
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
        }
    ),
    "impact_analyst": frozenset(
        {
            "analog_search",
            "event_study",  # design §8 (phase 4a)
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
        }
    ),
    "market_attributor": frozenset(  # phase 4b: quant code wrapped by an LLM (design §8)
        {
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
        }
    ),
    "reporter": frozenset(
        {"query_claims", "read_sibling_trail", "submit_report", "submit_changelog", "declare_done"}
    ),
    # Phase 4d, the verifier panel's two LLM roles (docs/decisions.md "Verifier panel").
    # The independent double estimate: the impact analyst's tools without read_sibling_trail
    # (and never grantable to it) and without report_to_orchestrator; its query_claims hides
    # claims written by analysts. It never sees forecasts, the changelog or the report.
    "independent_analyst": frozenset(
        {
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
        }
    ),
    "reasoning_reviewer": frozenset({"query_claims", "submit_verdict"}),
}
# 7c v2: roles that get propose_exposure_estimate when the scenario's research.exposure_reasoning
# is on (harness.tools.default_registry). Never in ROLE_PERMISSIONS, so a scenario without it
# lists exactly the tools it did before.
EXPOSURE_TOOL = "propose_exposure_estimate"
EXPOSURE_ROLES: tuple[str, ...] = ("impact_analyst", "independent_analyst")
# 7c v3: read-only market tools for the roles that weigh evidence contracts, in a scenario that
# lists any (harness.tools.default_registry ``market_reads``)
MARKET_READ_TOOLS: tuple[str, ...] = ("get_market_snapshot", "get_market_history", "search_markets")
MARKET_READ_ROLES: tuple[str, ...] = ("impact_analyst", "independent_analyst", "stance_researcher")
