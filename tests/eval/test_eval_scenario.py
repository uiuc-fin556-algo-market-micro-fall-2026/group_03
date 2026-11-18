"""scenarios/midterms_2026_eval.yaml (phase 4e full tier) is the shipped synthetic scenario with
only its id, dataset and budget changed, so a full-tier score evaluates the system as shipped."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from harness.core.scenario_config import load_scenario

REPO = Path(__file__).resolve().parents[2]
AT = datetime(2026, 9, 30, tzinfo=UTC)


def test_eval_scenario_changes_only_id_dataset_and_budget() -> None:
    shipped = load_scenario(REPO / "scenarios" / "midterms_2026_synthetic.yaml", created_at=AT)
    ev = load_scenario(REPO / "scenarios" / "midterms_2026_eval.yaml", created_at=AT)
    assert ev.scenario.id == "scn_midterms_2026_eval"
    assert ev.dataset == Path("data/synthetic/midterms_v1_s101")
    assert ev.driver_contract_ids == shipped.driver_contract_ids
    assert ev.target_tickers == shipped.target_tickers
    assert ev.research == shipped.research
    assert ev.analysis == shipped.analysis
    assert ev.verify == shipped.verify
    assert ev.scenario.trigger_rules == shipped.scenario.trigger_rules
    assert ev.scenario.question == shipped.scenario.question
    assert ev.scenario.domain_tags == shipped.scenario.domain_tags
