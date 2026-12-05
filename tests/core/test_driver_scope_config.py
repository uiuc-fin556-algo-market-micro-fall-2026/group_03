"""7c v3: driver scopes and evidence contracts in the scenario file, stored on the driver market,
and read by the copula, the attributor's controls and the router."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from harness.agents.probabilities import bayes_inputs
from harness.agents.setup import set_up
from harness.core.models import DriverMarket
from harness.core.scenario_config import ScenarioConfigError, load_scenario
from harness.core.scope import applies, outcome_scope, scopes
from harness.data.filestore import FileStoreAdapter
from harness.runtime.router import dependent_targets
from harness.store import RunStore

ROOT = Path(__file__).resolve().parents[2]
MINI = ROOT / "tests/fixtures/scenarios/mini_synthetic.yaml"
T0 = datetime(2026, 11, 3, 12, tzinfo=UTC)
SCOPED = """
driver_scopes:
  GOV_XX:
    targets: {SYN_XXUT: "Runs its business in the XX territory."}
evidence_contracts: []
"""


def scenario(tmp_path: Path, extra: str = SCOPED) -> Path:
    p = tmp_path / "s.yaml"
    p.write_text(MINI.read_text() + extra)
    return p


def test_scopes_load(tmp_path: Path) -> None:
    cfg = load_scenario(scenario(tmp_path), created_at=T0)
    assert dict(cfg.driver_scopes["GOV_XX"].targets) == {
        "SYN_XXUT": "Runs its business in the XX territory."
    }
    assert load_scenario(MINI, created_at=T0).driver_scopes == {}


@pytest.mark.parametrize(
    ("extra", "match"),
    [
        ("driver_scopes: {NOPE: {targets: {}}}", "not drivers"),
        ("driver_scopes: {GOV_XX: {targets: {SYN_ZZZ: x}}}", "not targets"),
        (
            "driver_scopes: {GOV_XX: {targets: {}}, HOUSE_D: {targets: {}},"
            " SENATE_D: {targets: {}}}",
            "at least one driver",
        ),
        ("evidence_contracts: [HOUSE_D]", "that are drivers"),
        ("evidence_contracts: [X, X]", "duplicate"),
    ],
)
def test_bad_scopes_are_refused(tmp_path: Path, extra: str, match: str) -> None:
    with pytest.raises(ScenarioConfigError, match=match):
        load_scenario(scenario(tmp_path, "\n" + extra + "\n"), created_at=T0)


@pytest.fixture
def stored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    monkeypatch.chdir(ROOT)
    cfg = load_scenario(scenario(tmp_path), created_at=T0)
    data = FileStoreAdapter(ROOT / cfg.dataset)
    store = RunStore.open(tmp_path / "s.sqlite", scenario_id=cfg.scenario.id)
    s = set_up(cfg, data=data, store=store.objects, as_of=T0)
    yield cfg, data, store, s
    store.close()


def test_the_scope_is_stored_on_the_driver_market_and_dropped_when_unscoped(stored) -> None:  # type: ignore[no-untyped-def]
    cfg, data, store, s = stored
    by = {m.contract_id: m for m in s.driver_markets}
    assert by["GOV_XX"].target_scope == ["tgt_SYN_XXUT"]
    assert by["HOUSE_D"].target_scope is None
    assert "target_scope" not in by["HOUSE_D"].model_dump(mode="json")
    assert DriverMarket.model_validate_json(by["GOV_XX"].model_dump_json()) == by["GOV_XX"]
    sc = scopes(s.driver_markets)
    gov_yes = next(o for o in s.outcomes if o.id == "out_GOV_XX_yes")
    house = next(o for o in s.outcomes if o.id == "out_HOUSE_D_yes")
    assert outcome_scope(gov_yes, sc) == frozenset({"tgt_SYN_XXUT"})
    assert applies(gov_yes, "tgt_SYN_XXUT", sc) and not applies(gov_yes, "tgt_SYN_NUL1", sc)
    assert outcome_scope(house, sc) is None and applies(house, "tgt_SYN_NUL1", sc)


def test_the_copula_joins_the_unscoped_drivers_only(stored) -> None:  # type: ignore[no-untyped-def]
    cfg, data, store, s = stored
    view = store.objects.as_of(T0)
    probs = {m.contract_id: 0.5 for m in s.driver_markets}
    _, corr = bayes_inputs(data, view, s.driver_markets, T0, probs, cfg.analysis)
    assert corr.contract_ids == ("HOUSE_D", "SENATE_D")


def test_the_router_and_attributor_reach_only_the_scoped_targets(stored) -> None:  # type: ignore[no-untyped-def]
    cfg, data, store, s = stored
    view = store.objects.as_of(T0)
    assert dependent_targets(view, "GOV_XX") == (["tgt_SYN_XXUT"], False)
    targets, fallback = dependent_targets(view, "HOUSE_D")
    assert fallback and len(targets) == 4


def test_evidence_contracts_are_listed_in_the_scenario_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.agents.setup import scenario_block

    monkeypatch.chdir(ROOT)
    text = MINI.read_text().replace(
        "drivers: [HOUSE_D, SENATE_D, GOV_XX]", "drivers: [HOUSE_D, SENATE_D]"
    )
    p = tmp_path / "e.yaml"
    p.write_text(text + "\nevidence_contracts: [GOV_XX, NOT_IN_DATA]\n")
    cfg = load_scenario(p, created_at=T0)
    data = FileStoreAdapter(ROOT / cfg.dataset)
    with RunStore.open(tmp_path / "e.sqlite", scenario_id=cfg.scenario.id) as store:
        s = set_up(cfg, data=data, store=store.objects, as_of=T0)
    assert [c.contract_id for c in s.evidence] == ["GOV_XX"]  # one venue; unknown ones left out
    block = scenario_block(cfg, s)
    assert "evidence only" in block and "- GOV_XX:" in block and "NOT_IN_DATA" not in block
    assert "evidence only" not in scenario_block(load_scenario(MINI, created_at=T0), s)
    # at each event the list holds the contracts open by then (a first trade can come later)
    from harness.agents.setup import at_time

    early = at_time(cfg, s, data, datetime(2026, 11, 1, tzinfo=UTC))
    assert early.evidence == [] and early.as_of == datetime(2026, 11, 1, tzinfo=UTC)
    assert [c.contract_id for c in at_time(cfg, early, data, T0).evidence] == ["GOV_XX"]
