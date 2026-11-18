"""GET /scenarios/{id}/what-if (session 5d, "Pick the winners").

The hand checks recompute the expected effect from two other endpoints (``/matrix`` cells and
``/drivers`` odds), not from the what-if code, on the scripted mini run (``mc_draws: 2000``):

- every driver picked: no outcome or band randomness is left, so the mean is the sum of the
  picked cells and the 80% interval is that sum +- z sd, with sd = sqrt(sum of the picked
  cells' variances) (a sum of normals), up to Monte Carlo error;
- one driver picked: the change against market odds is (1 - p)(yes - no) for a yes pick, up to
  Monte Carlo error.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from statistics import NormalDist
from typing import Any

import pytest
from api_run import SCENARIO_ID
from fastapi.testclient import TestClient

from harness.core.models import Forecast
from harness.store import RunStore

BASE = f"/scenarios/{SCENARIO_ID}"
BEFORE = "2026-11-03T12:00:00Z"  # no driver resolved yet
AFTER = "2026-11-04T12:00:00Z"  # SENATE_D resolved no on its venue of record
N = 2000  # mc_draws of mini_api.yaml
Z80 = NormalDist().inv_cdf(0.9)


def what_if(client: TestClient, picks: str = "", as_of: str = BEFORE) -> Any:
    r = client.get(f"{BASE}/what-if", params={"picks": picks, "as_of": as_of})
    assert r.status_code == 200, r.text
    return r.json()


def cells(client: TestClient, as_of: str) -> dict[tuple[str, str], dict[str, Any]]:
    m = client.get(f"{BASE}/matrix", params={"as_of": as_of}).json()
    return {(c["outcome_id"], c["target_id"]): c for c in m["cells"]}


def odds(client: TestClient, as_of: str) -> dict[str, float]:
    d = client.get(f"{BASE}/drivers", params={"as_of": as_of}).json()
    return {x["driver"]["contract_id"]: x["probability_of_record"] for x in d["drivers"]}


def mean_sd(c: dict[str, Any]) -> tuple[float, float]:
    """A cell for the arithmetic: a null counts as no effect (never shown as 0)."""
    if c["status"] == "no_detectable_effect":
        assert "mean" not in c
        return 0.0, 0.0
    return c["mean"], c["sd"]


def test_every_driver_picked_is_the_sum_of_the_picked_cells(client: TestClient) -> None:
    body = what_if(client, "HOUSE_D:yes,SENATE_D:no,GOV_XX:yes")
    out = {d["contract_id"]: d for d in body["drivers"]}
    picked = {"HOUSE_D": "yes", "SENATE_D": "no", "GOV_XX": "yes"}
    assert {k: v["picked"] for k, v in out.items()} == picked
    cs = cells(client, BEFORE)
    checked = 0
    for t in body["targets"]:
        tid = t["target_id"]
        parts = [mean_sd(cs[(out[c][f"{v}_outcome_id"], tid)]) for c, v in picked.items()]
        if all(sd == 0 and m == 0 for m, sd in parts):
            assert t["picked"]["status"] == "no_detectable_effect"
            assert "mean" not in t["picked"] and "change" not in t
            continue
        mean = sum(m for m, _ in parts)
        sd = math.sqrt(sum(s * s for _, s in parts))
        se = sd / math.sqrt(N)
        got = t["picked"]
        assert got["status"] == "estimated"
        assert got["mean"] == pytest.approx(mean, abs=4 * se)
        assert got["sd"] == pytest.approx(sd, rel=0.1)
        assert got["ci_level"] == pytest.approx(0.8)
        assert got["ci_low"] == pytest.approx(mean - Z80 * sd, abs=6 * se)
        assert got["ci_high"] == pytest.approx(mean + Z80 * sd, abs=6 * se)
        assert got["probabilities_used"][out["HOUSE_D"]["yes_outcome_id"]] == 1.0
        assert got["probabilities_used"][out["SENATE_D"]["yes_outcome_id"]] == 0.0
        assert sum(got["shape"]["density"]) > 0
        checked += 1
    assert checked >= 1  # the mini run has an estimated target (SYN_ENRG)


def test_one_pick_moves_the_mean_by_its_share(client: TestClient) -> None:
    body = what_if(client, "SENATE_D:yes")
    p = odds(client, BEFORE)["SENATE_D"]
    cs = cells(client, BEFORE)
    [enrg] = [t for t in body["targets"] if t["target_id"] == "tgt_SYN_ENRG"]
    (yes, _), (no, _) = (mean_sd(cs[(f"out_SENATE_D_{o}", "tgt_SYN_ENRG")]) for o in ("yes", "no"))
    expected = (1 - p) * (yes - no)
    se = abs(yes - no) * math.sqrt(p * (1 - p) / N)
    assert enrg["change"] == pytest.approx(expected, abs=4 * se + 0.02 * abs(expected))
    assert enrg["change"] == pytest.approx(enrg["picked"]["mean"] - enrg["market"]["mean"])
    [effect] = enrg["picks"]
    assert effect["shift"] == pytest.approx(expected)  # the exact arithmetic share
    assert effect["p_market"] == pytest.approx(p)
    assert enrg["rests_on"] == {"picks": 1, "estimated": 1, "no_detectable_effect": 0, "pending": 0}


def test_picks_with_no_detectable_effect_say_so_and_change_nothing(client: TestClient) -> None:
    body = what_if(client, "HOUSE_D:yes,GOV_XX:no")
    [enrg] = [t for t in body["targets"] if t["target_id"] == "tgt_SYN_ENRG"]
    assert enrg["rests_on"] == {"picks": 2, "estimated": 0, "no_detectable_effect": 2, "pending": 0}
    for e in enrg["picks"]:
        assert e["cell_status"] == "no_detectable_effect"
        assert "cell_mean" not in e and "shift" not in e
    assert "change" not in enrg  # a status, never 0
    # common random numbers: a pick with no effect leaves every draw as it was
    assert enrg["picked"]["mean"] == enrg["market"]["mean"]
    assert enrg["picked"]["ci_low"] == enrg["market"]["ci_low"]


def test_no_picks_is_the_market_forecast(client: TestClient, store: RunStore) -> None:
    """At a time when a forecast version was written, the market result is that version."""
    versions = [
        f
        for f in store.objects.history("fct_tgt_SYN_ENRG")
        if isinstance(f, Forecast) and f.status == "estimated"
    ]
    v = versions[-1]
    at = v.created_at.isoformat().replace("+00:00", "Z")
    body = what_if(client, "", at)
    [enrg] = [t for t in body["targets"] if t["target_id"] == "tgt_SYN_ENRG"]
    assert enrg["picked"] == enrg["market"]
    assert enrg["market"]["mean"] == pytest.approx(v.mean, abs=1e-12)
    assert enrg["market"]["ci_low"] == pytest.approx(v.ci_low, abs=1e-12)
    assert "change" not in enrg and enrg["picks"] == []
    assert all(d.get("picked") is None for d in body["drivers"])


def test_resolved_drivers_are_shown_and_cannot_be_contradicted(client: TestClient) -> None:
    before = {d["contract_id"]: d for d in what_if(client, "", BEFORE)["drivers"]}
    assert "resolved" not in before["SENATE_D"]  # not known yet at that time
    after = {d["contract_id"]: d for d in what_if(client, "", AFTER)["drivers"]}
    assert after["SENATE_D"]["resolved"] == "no" and after["SENATE_D"]["p"] == 0.0
    what_if(client, "SENATE_D:no", AFTER)  # agreeing with the result is allowed
    r = client.get(f"{BASE}/what-if", params={"picks": "SENATE_D:yes", "as_of": AFTER})
    assert r.status_code == 422 and "already resolved no" in r.json()["detail"]
    what_if(client, "SENATE_D:yes", BEFORE)  # before the result it is an open question
    # phase 5e: a screen can ask for such a pick to be dropped (and told) instead of a 422
    r = client.get(
        f"{BASE}/what-if",
        params={"picks": "SENATE_D:yes,HOUSE_D:no", "as_of": AFTER, "on_resolved": "drop"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["dropped"] == [{"contract_id": "SENATE_D", "resolved": "no"}]
    assert {d["contract_id"]: d.get("picked") for d in body["drivers"]}["SENATE_D"] is None


@pytest.mark.parametrize(
    ("picks", "says"),
    [
        ("NOPE:yes", "unknown contract id"),
        ("HOUSE_D:maybe", "CONTRACT:yes or CONTRACT:no"),
        ("HOUSE_D", "CONTRACT:yes or CONTRACT:no"),
        (":yes", "CONTRACT:yes or CONTRACT:no"),
        ("HOUSE_D:yes,HOUSE_D:no", "more than once"),
        (",".join(f"C{i}:yes" for i in range(65)), "at most 64"),
    ],
)
def test_invalid_picks_are_rejected(client: TestClient, picks: str, says: str) -> None:
    r = client.get(f"{BASE}/what-if", params={"picks": picks, "as_of": BEFORE})
    assert r.status_code == 422
    assert says in r.json()["detail"]


def test_unpicked_drivers_stay_at_their_market_odds(client: TestClient) -> None:
    body = what_if(client, "SENATE_D:yes")
    p = odds(client, BEFORE)
    [enrg] = [t for t in body["targets"] if t["target_id"] == "tgt_SYN_ENRG"]
    used = enrg["picked"]["probabilities_used"]
    assert used["out_HOUSE_D_yes"] == pytest.approx(p["HOUSE_D"])
    assert used["out_GOV_XX_yes"] == pytest.approx(p["GOV_XX"])
    assert used["out_SENATE_D_yes"] == 1.0
    assert body["horizon_days"] == 1.0
    labels = {
        d["driver"]["contract_id"]: d.get("outcome_label")
        for d in client.get(f"{BASE}/drivers", params={"as_of": BEFORE}).json()["drivers"]
    }
    assert {d["contract_id"]: d.get("label") for d in body["drivers"]} == labels
    assert body["meta"]["as_of"] == BEFORE


def _digest(run: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(run.iterdir()):
        if f.is_file():
            h.update(f.name.encode() + f.read_bytes())
    return h.hexdigest()


def test_nothing_is_written(client: TestClient, runs_root: Path, store: RunStore) -> None:
    run = runs_root / "api_test"
    before = _digest(run)
    n = store.db.read("SELECT COUNT(*) FROM forecasts")[0][0]
    for picks in ("", "SENATE_D:yes", "HOUSE_D:no,GOV_XX:yes,SENATE_D:no"):
        what_if(client, picks)
    assert _digest(run) == before
    assert store.db.read("SELECT COUNT(*) FROM forecasts")[0][0] == n
