"""Per-role tool permissions (docs/design.md §8, mapped to concrete phase-2 tools).

Design §8 names capabilities, not tools; this table is that mapping, approved in session 2b.
ASSUMPTION: the impact analyst also holds the price tools, ``fetch_page`` and ``company_lookup``
(beyond §8), so a price-data reference can be checked and a document quoted. The planner holds
no write tools: its plan comes back through ``submit_plan`` (validated, stores nothing) and
runtime code stores it (2c). See docs/decisions.md "Tool layer: permissions".
Phase 3 adds grant/revoke.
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
    # analysis (phase 4 adds the rest)
    "analog_search",
    # knowledge
    "write_claim",
    "query_claims",
    "update_actor_profile",
    "read_sibling_trail",
    # planning (2c), reporting (2d) and the changelog (3d)
    "submit_plan",
    "submit_report",
    "submit_changelog",
    # control
    "propose_estimate",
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
    "reporter": frozenset(
        {"query_claims", "read_sibling_trail", "submit_report", "submit_changelog", "declare_done"}
    ),
}
