"""7c v3 display: scoped drivers in the matrix, the what-if picks and the evidence graph.

On the mini fixture with GOV_XX scoped to SYN_XXUT (tests/runtime/test_replay_scoped.py): the
decoy SYN_NUL1 has no GOV_XX cell and is "not exposed" to a GOV_XX pick, never "pending".
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from api_run import LOCAL
from conftest import open_data
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "agents"))
sys.path.insert(0, str(ROOT / "tests" / "runtime"))

from test_replay_scoped import DECOY, EXPOSED, FACT  # noqa: E402
from test_replay_scoped import run as scoped_run  # noqa: E402, F401

from harness.api import graph as graph_module  # noqa: E402
from harness.api.app import create_app  # noqa: E402


@pytest.fixture(scope="module")
def client(scoped_run) -> Iterator[tuple[TestClient, str]]:  # type: ignore[no-untyped-def]  # noqa: F811
    cfg, out, result, prompts = scoped_run
    app = create_app(out.parent, open_data)
    with TestClient(app, base_url=LOCAL) as c:
        yield c, cfg.scenario.id
    app.state.registry.close()


def test_the_matrix_lists_scoped_drivers_last_with_their_scope(client) -> None:  # type: ignore[no-untyped-def]
    c, sid = client
    m = c.get(f"/scenarios/{sid}/matrix").json()
    assert m["scopes"] == {"GOV_XX": [EXPOSED]}
    assert [o["id"] for o in m["outcomes"]][-2:] == ["out_GOV_XX_yes", "out_GOV_XX_no"]
    gov = {(x["outcome_id"], x["target_id"]) for x in m["cells"] if "GOV_XX" in x["outcome_id"]}
    assert {t for _, t in gov} == {EXPOSED}  # the decoy has no cell: not exposed, not a null


def test_a_pick_outside_its_scope_is_not_exposed_not_pending(client) -> None:  # type: ignore[no-untyped-def]
    c, sid = client
    w = c.get(f"/scenarios/{sid}/what-if", params={"picks": "GOV_XX:yes"}).json()
    by = {t["target_id"]: t for t in w["targets"]}
    assert by[DECOY]["not_exposed"] == ["GOV_XX"]
    assert by[DECOY]["rests_on"] == {
        "picks": 0,
        "estimated": 0,
        "no_detectable_effect": 0,
        "pending": 0,
    }
    assert "change" not in by[DECOY] and by[DECOY]["picks"] == []
    assert "not_exposed" not in by[EXPOSED] and by[EXPOSED]["rests_on"]["picks"] == 1
    drivers = {d["contract_id"]: d for d in w["drivers"]}
    assert drivers["GOV_XX"]["scope"] == [EXPOSED] and "scope" not in drivers["HOUSE_D"]
    assert [d["contract_id"] for d in w["drivers"]][-1] == "GOV_XX"  # scoped drivers last


def test_the_graph_lists_the_targets_scoped_drivers_with_fact_and_reasoning(
    client,  # type: ignore[no-untyped-def]
    scoped_run,  # type: ignore[no-untyped-def]  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c, sid = client
    cfg = scoped_run[0]
    # the run's in-memory config carries the scope; the scenario file on disk has none
    monkeypatch.setattr(graph_module, "require_config", lambda r: cfg)
    g = c.get(f"/scenarios/{sid}/targets/SYN_XXUT/graph").json()
    [d] = g["scoped_drivers"]
    assert d["contract_id"] == "GOV_XX" and d["exposure_fact"] == FACT
    assert 0.0 <= d["probability"] <= 1.0
    yes = next(x for x in d["cells"] if x["outcome_id"] == "out_GOV_XX_yes")
    assert yes["status"] == "estimated" and yes["estimates"]
    assert "territory" in yes["estimates"][0]["rationale"]  # the analyst's reasoning
    decoy = c.get(f"/scenarios/{sid}/targets/SYN_NUL1/graph").json()
    assert "scoped_drivers" not in decoy  # no scoped driver applies: absent
