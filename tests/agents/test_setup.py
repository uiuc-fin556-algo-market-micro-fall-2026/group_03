"""Run setup (code, before the planner): drivers, outcomes and configured targets."""

from __future__ import annotations

from pathlib import Path

import pytest
from agents_samples import mini_scenario
from tools_samples import AS_OF, FIXTURE, SCENARIO_ID

from harness.agents.setup import SetupError, scenario_block, set_up
from harness.core.models import DriverMarket, ImpactTarget, Outcome, Scenario
from harness.data.filestore import FileStoreAdapter
from harness.store import RunStore

DATA = FileStoreAdapter(FIXTURE)


def test_setup_stores_scenario_drivers_outcomes_and_targets(
    tmp_path: Path, run_store: RunStore
) -> None:
    cfg = mini_scenario(tmp_path)
    s = set_up(cfg, data=DATA, store=run_store.objects, as_of=AS_OF)
    store = run_store.objects
    assert isinstance(store.get(SCENARIO_ID), Scenario)
    assert [m.id for m in s.driver_markets] == ["mkt_HOUSE_D", "mkt_SENATE_D", "mkt_GOV_XX"]
    assert store.query(DriverMarket) == sorted(s.driver_markets, key=lambda m: m.id)
    house = store.get("mkt_HOUSE_D")
    assert isinstance(house, DriverMarket)
    assert house.venue == "VENUE_A"  # first venue alphabetically (venue of record)
    assert house.outcome_id == "out_HOUSE_D_yes" and house.resolution is None
    assert [o.id for o in s.outcomes] == [
        "out_HOUSE_D_yes",
        "out_HOUSE_D_no",
        "out_SENATE_D_yes",
        "out_SENATE_D_no",
        "out_GOV_XX_yes",
        "out_GOV_XX_no",
    ]
    no = store.get("out_HOUSE_D_no")
    assert isinstance(no, Outcome) and no.components == {"HOUSE_D": False}
    assert [t.id for t in s.targets] == ["tgt_SYN_ENRG", "tgt_SYN_NUL1"]
    enrg = store.get("tgt_SYN_ENRG")
    assert isinstance(enrg, ImpactTarget)
    assert (enrg.target_id, enrg.kind, enrg.ticker) == ("SYN_ENRG", "asset", "SYN_ENRG")
    assert enrg.metadata["name"] == "Synthetic Petroleum Corp"
    assert enrg.metadata["entity_id"] == "CO_SYN_ENRG"
    assert all(o.created_at == AS_OF for o in [*s.driver_markets, *s.outcomes, *s.targets])


def test_venue_of_record_from_settings(tmp_path: Path, run_store: RunStore) -> None:
    cfg = mini_scenario(tmp_path, research="research: {venue_of_record: VENUE_B}\n")
    with pytest.raises(SetupError, match="GOV_XX.*VENUE_B"):  # GOV_XX is not on B yet
        set_up(cfg, data=DATA, store=run_store.objects, as_of=AS_OF)


def test_a_driver_not_open_at_as_of_is_an_error(tmp_path: Path, run_store: RunStore) -> None:
    cfg = mini_scenario(tmp_path)
    early = AS_OF.replace(year=2026, month=10, day=1)
    with pytest.raises(SetupError, match="not open"):
        set_up(cfg, data=DATA, store=run_store.objects, as_of=early)


def test_target_without_entity_or_prices_is_kept_with_a_note(
    tmp_path: Path, run_store: RunStore
) -> None:
    cfg = mini_scenario(tmp_path, targets=["SYN_ENRG", "NOPE"])
    s = set_up(cfg, data=DATA, store=run_store.objects, as_of=AS_OF)
    nope = run_store.objects.get("tgt_NOPE")
    assert isinstance(nope, ImpactTarget) and nope.metadata == {}
    assert any("NOPE" in n and "price" in n for n in s.notes)


def test_discovery_setup_stores_no_targets(tmp_path: Path, run_store: RunStore) -> None:
    s = set_up(mini_scenario(tmp_path, targets=[]), data=DATA, store=run_store.objects, as_of=AS_OF)
    assert s.targets == [] and s.discovery
    assert run_store.objects.query(ImpactTarget) == []


def test_scenario_block_lists_question_drivers_outcomes_targets(
    tmp_path: Path, run_store: RunStore
) -> None:
    cfg = mini_scenario(tmp_path)
    block = scenario_block(cfg, set_up(cfg, data=DATA, store=run_store.objects, as_of=AS_OF))
    for text in ("If X happens", "HOUSE_D", "out_HOUSE_D_yes", "out_GOV_XX_no", "tgt_SYN_ENRG"):
        assert text in block
    assert AS_OF.isoformat() in block


def test_scenario_block_announces_discovery(tmp_path: Path, run_store: RunStore) -> None:
    cfg = mini_scenario(tmp_path, targets=[])
    block = scenario_block(cfg, set_up(cfg, data=DATA, store=run_store.objects, as_of=AS_OF))
    assert "lists no targets" in block


def test_the_scenarios_own_outcome_words(tmp_path: Path, run_store: RunStore) -> None:
    """Phase 5e: optional driver_labels become the outcome labels; others keep the old wording."""
    cfg = mini_scenario(
        tmp_path,
        research="driver_labels:\n  HOUSE_D: {yes_label: House flips, no_label: House holds}\n",
    )
    s = set_up(cfg, data=DATA, store=run_store.objects, as_of=AS_OF)
    labels = {o.id: o.label for o in s.outcomes}
    assert labels["out_HOUSE_D_yes"] == "House flips"
    assert labels["out_HOUSE_D_no"] == "House holds"
    assert labels["out_SENATE_D_no"] == f"not: {labels['out_SENATE_D_yes']}"
