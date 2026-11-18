"""GET /scenarios/{id}/drivers (phase 5a, added in the plan): odds per venue at as_of."""

from __future__ import annotations

from datetime import datetime, timedelta

from api_run import SCENARIO_ID, START
from fastapi.testclient import TestClient

from harness.core.models import DriverMarket, Event, Forecast
from harness.store import RunStore

URL = f"/scenarios/{SCENARIO_ID}/drivers"


def iso(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def test_every_driver_with_its_venues(client: TestClient) -> None:
    body = client.get(URL).json()
    assert [d["driver"]["contract_id"] for d in body["drivers"]] == [
        "GOV_XX",
        "HOUSE_D",
        "SENATE_D",
    ]
    for d in body["drivers"]:
        record = [v for v in d["venues"] if v["of_record"]]
        assert len(record) == 1 and record[0]["venue"] == d["driver"]["venue"]
        assert d["outcome_label"]
        for v in d["venues"]:
            assert v["series"], v["venue"]
            for pt in v["series"]:
                assert 0.0 <= pt["p"] <= 1.0
                assert body["series_from"] <= pt["ts"] <= body["meta"]["as_of"]
            hours = [pt["ts"][:13] for pt in v["series"]]
            assert len(hours) == len(set(hours))  # one point per hour


def test_the_probability_of_record_is_what_each_forecast_used(
    client: TestClient, store: RunStore
) -> None:
    markets = {m.contract_id: m for m in store.objects.query(DriverMarket)}
    for f in store.objects.query(Forecast):
        for v in store.objects.history(f.id):
            assert isinstance(v, Forecast)
            if not v.probabilities_used:
                continue
            body = client.get(URL, params={"as_of": iso(v.created_at)}).json()
            for d in body["drivers"]:
                yes = markets[d["driver"]["contract_id"]].outcome_id
                if yes in v.probabilities_used:
                    assert d["probability_of_record"] == v.probabilities_used[yes], (v.id, yes)


def test_seven_day_change_is_absent_without_a_quote_a_week_earlier(client: TestClient) -> None:
    """The mini dataset covers three days, so no venue has a quote seven days back."""
    for d in client.get(URL).json()["drivers"]:
        for v in d["venues"]:
            assert "p" in v and "p_7d_ago" not in v and "change_7d" not in v


def test_markers_are_the_runs_market_move_and_resolution_events(
    client: TestClient, store: RunStore
) -> None:
    events = [e for e in store.objects.query(Event) if e.kind in ("market_move", "resolution")]
    assert events
    body = client.get(URL).json()
    got = {m["event_id"] for d in body["drivers"] for m in d["markers"]}
    assert got == {e.id for e in events}
    moves = [m for d in body["drivers"] for m in d["markers"] if m["kind"] == "market_move"]
    assert all("p_before" in m and "p_after" in m for m in moves)


def test_nothing_after_as_of(client: TestClient) -> None:
    t = START + timedelta(hours=10)
    early = client.get(URL, params={"as_of": iso(t)}).json()
    late = client.get(URL).json()
    for d in early["drivers"]:
        for v in d["venues"]:
            assert all(pt["ts"] <= iso(t) for pt in v["series"])
            assert "quote_ts" not in v or v["quote_ts"] <= iso(t)
        assert all(m["at"] <= iso(t) for m in d["markers"])
    n_early = sum(len(m) for m in (d["markers"] for d in early["drivers"]))
    n_late = sum(len(m) for m in (d["markers"] for d in late["drivers"]))
    assert n_early < n_late


def test_a_resolution_shows_only_once_it_is_public(client: TestClient) -> None:
    late = client.get(URL).json()
    resolved = [
        (d["driver"]["contract_id"], v)
        for d in late["drivers"]
        for v in d["venues"]
        if v["of_record"] and "resolution" in v
    ]
    assert resolved
    for cid, v in resolved:
        d = next(x for x in late["drivers"] if x["driver"]["contract_id"] == cid)
        assert d["probability_of_record"] == (1.0 if v["resolution"] == "yes" else 0.0)
        before = datetime.fromisoformat(v["resolved_at"].replace("Z", "+00:00")) - timedelta(
            seconds=1
        )
        early = client.get(URL, params={"as_of": iso(before)}).json()
        e = next(x for x in early["drivers"] if x["driver"]["contract_id"] == cid)
        assert all("resolution" not in x for x in e["venues"])


def test_series_from_sets_the_window(client: TestClient) -> None:
    t = iso(START + timedelta(hours=12))
    body = client.get(URL, params={"series_from": t}).json()
    assert body["series_from"] == t
    assert all(pt["ts"] >= t for d in body["drivers"] for v in d["venues"] for pt in v["series"])
    bad = client.get(URL, params={"series_from": "2030-01-01T00:00:00Z"})
    assert bad.status_code == 422
