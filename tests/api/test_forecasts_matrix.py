"""GET /scenarios/{id}/forecasts and /matrix (phase-5.md §5a): as_of reads, shape, null handling."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from api_run import LOCAL, SCENARIO_ID
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.core.models import Forecast
from harness.store import RunStore

BASE = f"/scenarios/{SCENARIO_ID}"


def versions(store: RunStore) -> list[Forecast]:
    out = [v for f in store.objects.query(Forecast) for v in store.objects.history(f.id)]
    return [v for v in out if isinstance(v, Forecast)]


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def test_forecasts_are_the_versions_current_at_as_of(client: TestClient, store: RunStore) -> None:
    for v in versions(store):
        body = client.get(f"{BASE}/forecasts", params={"as_of": iso(v.created_at)}).json()
        got = {f["target_id"]: f for f in body["forecasts"]}
        cur = store.objects.as_of(v.created_at).get(v.id)
        assert isinstance(cur, Forecast)
        assert got[v.target_id]["version"] == cur.version
        assert got[v.target_id]["as_of"] == iso(cur.as_of)


def test_an_estimated_forecast_carries_its_numbers_and_shape(client: TestClient) -> None:
    body = client.get(f"{BASE}/forecasts", params={"target": "SYN_ENRG"}).json()
    [f] = body["forecasts"]
    assert f["status"] == "estimated" and f["method"].startswith("bayesian")
    assert [i["level"] for i in f["intervals"]] == [0.5, 0.8, 0.95]
    s = f["shape"]
    assert len(s["bin_edges"]) == len(s["density"]) + 1
    edges = s["bin_edges"]
    area = sum(d * (b - a) for d, a, b in zip(s["density"], edges, edges[1:], strict=False))
    assert abs(area - s["mass_in_range"]) < 1e-9
    assert "band_widening" in s and s["widening_level"] == f["ci_level"]
    assert "shape_note" not in f


def test_a_band_widens_some_earlier_forecast(client: TestClient, store: RunStore) -> None:
    """Before the drivers resolve, the probability band widens the interval (factor > 1)."""
    est = [v for v in versions(store) if v.status == "estimated"]
    factors = [v.shape.band_widening for v in est if v.shape and v.shape.band_widening]
    assert any(f > 1.0 for f in factors), factors


def _no_numbers(item: dict[str, Any]) -> None:
    for key in ("mean", "sd", "ci_low", "ci_high", "ci_level", "intervals", "shape"):
        assert key not in item, key


def test_a_null_forecast_has_a_status_and_no_mean_key(client: TestClient) -> None:
    body = client.get(f"{BASE}/forecasts").json()
    nulls = [f for f in body["forecasts"] if f["status"] == "no_detectable_effect"]
    assert {f["target_id"] for f in nulls} == {"tgt_SYN_NUL1", "tgt_SYN_WEAK", "tgt_SYN_XXUT"}
    for f in nulls:
        _no_numbers(f)
        assert "null" not in str(f.values())


def test_unknown_target_is_404(client: TestClient) -> None:
    assert client.get(f"{BASE}/forecasts", params={"target": "NOPE"}).status_code == 404


def test_the_matrix_has_every_outcome_and_target(client: TestClient) -> None:
    body = client.get(f"{BASE}/matrix").json()
    assert len(body["outcomes"]) == 6 and len(body["targets"]) == 4
    assert len(body["cells"]) == 24
    by = {(c["outcome_id"], c["target_id"]): c for c in body["cells"]}
    yes, no = by[("out_SENATE_D_yes", "tgt_SYN_ENRG")], by[("out_SENATE_D_no", "tgt_SYN_ENRG")]
    assert yes["status"] == no["status"] == "estimated"
    assert yes["mean"] == -0.05 and no["mean"] == 0.03  # the scripted analysts' numbers
    assert yes["ci_low"] < yes["mean"] < yes["ci_high"] and yes["ci_level"] == 0.8
    assert yes["method"] == "research"


def test_a_null_cell_has_a_status_and_no_mean_key(client: TestClient) -> None:
    body = client.get(f"{BASE}/matrix").json()
    nulls = [c for c in body["cells"] if c["status"] == "no_detectable_effect"]
    assert len(nulls) == 22
    for c in nulls:
        _no_numbers(c)
        assert c["null_ids"]


def test_matrix_cells_are_the_inputs_of_every_stored_forecast_version(
    client: TestClient, store: RunStore
) -> None:
    """The API's cells come from exactly the inputs the forecaster used at each version."""
    for v in versions(store):
        body = client.get(f"{BASE}/matrix", params={"as_of": iso(v.created_at)}).json()
        mine = [c for c in body["cells"] if c["target_id"] == v.target_id]
        used = [e for c in mine for e in c["estimate_ids"] if e not in c.get("pending_ids", [])]
        assert sorted(used) == sorted(v.input_estimate_ids), (v.id, v.version)
        assert v.status != "estimated" or any(c["status"] == "estimated" for c in mine)


def test_without_the_unchanged_scenario_file_the_matrix_is_409(
    runs_root: Path, tmp_path: Path
) -> None:
    """A copy of the run whose scenario file is gone: forecasts still read, the matrix refuses."""
    run = tmp_path / "runs" / "api_test"
    run.mkdir(parents=True)
    shutil.copy(runs_root / "api_test" / "store.sqlite", run / "store.sqlite")
    manifest = json.loads((runs_root / "api_test" / "run_manifest.json").read_text())
    manifest["scenario_path"] = str(tmp_path / "gone.yaml")
    (run / "run_manifest.json").write_text(json.dumps(manifest))
    app = create_app(tmp_path / "runs")
    with TestClient(app, base_url=LOCAL) as c:
        assert c.get(f"{BASE}/forecasts").status_code == 200
        r = c.get(f"{BASE}/matrix")
        assert r.status_code == 409 and "scenario file" in r.json()["detail"]
    app.state.registry.close()
