"""GET /scenarios/{id}/drivers (phase 5a, added in the plan): odds per venue at as_of."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from api_run import LOCAL, SCENARIO_ID, START
from conftest import open_data
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.core.models import DriverMarket, Event, Forecast, MarketEvidence
from harness.store import RunStore

URL = f"/scenarios/{SCENARIO_ID}/drivers"
START_ISO = START.isoformat().replace("+00:00", "Z")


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
    got = {m["event_id"] for d in body["drivers"] for m in d["markers"] if "event_id" in m}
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


# ------------------------------------------------------------------ confounded windows

BAR = datetime(2026, 11, 3, 15, tzinfo=UTC)


def expected_confounded(store: RunStore, at: datetime) -> dict[str, set[str]]:
    """contract -> excluded bars in the market evidence visible at ``at`` (not via the API)."""
    out: dict[str, set[str]] = {}
    for m in store.objects.as_of(at).query(MarketEvidence):
        for w in m.excluded_windows:
            ts = datetime.fromisoformat(w["ts"].replace("Z", "+00:00"))
            if ts <= at:
                out.setdefault(m.contract_id, set()).add(iso(ts))
    return out


def shown_confounded(body: dict) -> dict[str, set[str]]:  # type: ignore[type-arg]
    return {
        d["driver"]["contract_id"]: {m["at"] for m in d["markers"] if m["kind"] == "confounded"}
        for d in body["drivers"]
        if any(m["kind"] == "confounded" for m in d["markers"])
    }


def test_the_runs_confounded_windows_are_marked(client: TestClient, store: RunStore) -> None:
    """The attributor's own exclusions (the mini run has some), at several times."""
    clock = max(d.clock_time for d in store.logs.replay_days())
    want = expected_confounded(store, clock)
    assert want, "the mini replay excludes at least one confounded bar"
    for at in (START + timedelta(hours=12), clock - timedelta(hours=6), clock):
        body = client.get(URL, params={"as_of": iso(at)}).json()
        assert shown_confounded(body) == expected_confounded(store, at), at
    body = client.get(URL).json()
    for d in body["drivers"]:
        for m in d["markers"]:
            if m["kind"] == "confounded":
                assert "event_id" not in m and m["factor_id"] and "z" in m


@pytest.fixture(scope="module")
def confounded_client(
    runs_root: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[TestClient]:
    """A copy of the full run where two targets' HOUSE_D market evidence (a new version written at
    the run's clock) excludes the same extra bar, with different z."""
    run = tmp_path_factory.mktemp("conf") / "api_test"
    run.mkdir()
    for name in ("store.sqlite", "run_manifest.json"):
        shutil.copy(runs_root / "api_test" / name, run / name)
    with RunStore.open(run / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        clock = max(d.clock_time for d in s.logs.replay_days())
        house = [m for m in s.objects.query(MarketEvidence) if m.contract_id == "HOUSE_D"][:2]
        assert len(house) == 2
        for m, z in zip(house, (4.1, -6.3), strict=True):
            bar = {"ts": BAR.isoformat(), "dp": 0.04, "factor_id": "RATES", "factor_return": -0.03}
            s.objects.put(
                m.next_version(
                    created_at=clock, excluded_windows=[*m.excluded_windows, bar | {"z": z}]
                )
            )
    app = create_app(run.parent, open_data)
    with TestClient(app, base_url=LOCAL) as c:
        yield c
    app.state.registry.close()


def test_one_marker_per_bar_whichever_targets_flagged_it(confounded_client: TestClient) -> None:
    body = confounded_client.get(URL).json()
    house = next(d for d in body["drivers"] if d["driver"]["contract_id"] == "HOUSE_D")
    bar = [m for m in house["markers"] if m["kind"] == "confounded" and m["at"] == iso(BAR)]
    assert bar == [{"kind": "confounded", "at": iso(BAR), "factor_id": "RATES", "z": -6.3}]
    others = [d for d in body["drivers"] if d["driver"]["contract_id"] != "HOUSE_D"]
    assert not any(m["at"] == iso(BAR) for d in others for m in d["markers"])
    times = [m["at"] for m in house["markers"]]
    assert times == sorted(times)


def test_a_bar_is_marked_only_once_its_evidence_exists(
    confounded_client: TestClient, store: RunStore
) -> None:
    """Before the evidence that flagged the extra bar was written, its marker isn't there."""
    clock = max(d.clock_time for d in store.logs.replay_days())
    early = confounded_client.get(URL, params={"as_of": iso(clock - timedelta(hours=1))}).json()
    assert not any(m["at"] == iso(BAR) for d in early["drivers"] for m in d["markers"])


def test_event_labels_are_short_handled_and_known_at_as_of(
    client: TestClient, store: RunStore
) -> None:
    """Phase 5e: labels for the new sources the run handled and the published results."""
    from harness.api.drivers import short_label

    body = client.get(f"/scenarios/{SCENARIO_ID}/drivers", params={"series_from": START_ISO}).json()
    events = body["events"]
    assert events, "the mini run handled news and published results"
    handled = {x.event_id for x in store.logs.routes(run_id="api_test") if x.status == "handled"}
    for e in events:
        assert e["title"]
        if e["kind"] == "new_source":
            assert e["event_id"] in handled and len(e["label"]) <= 18
        else:  # results name their contracts (merged when published together)
            assert e["kind"] == "resolution" and len(e["label"]) <= 32
            assert ": " in e["label"]
    assert any(e["kind"] == "resolution" for e in events)
    early = client.get(
        f"/scenarios/{SCENARIO_ID}/drivers",
        params={"as_of": "2026-11-03T12:00:00Z", "series_from": START_ISO},
    ).json()["events"]
    assert all(e["at"] <= "2026-11-03T12:00:00Z" for e in early)
    assert not any(e["kind"] == "resolution" for e in early)  # not published yet
    assert short_label("Synthetic Petroleum Corp company update") == "Synthetic…"
    assert short_label("Short title") == "Short title"
    assert short_label("Averyveryverylongwordindeed") == "Averyveryverylong…"


def test_results_published_at_one_time_share_one_label(client: TestClient) -> None:
    """5e review: HOUSE_D and SENATE_D publish at the same hour; one label names both."""
    events = client.get(URL, params={"series_from": START_ISO}).json()["events"]
    results = [e for e in events if e["kind"] == "resolution"]
    assert len({e["at"] for e in results}) == len(results)  # one label per publish time
    both = next(e for e in results if "," in e["label"])
    assert both["label"] == "HOUSE_D, SENATE_D: No" and "contract_id" not in both
    assert "HOUSE_D resolved No" in both["title"] and "SENATE_D resolved No" in both["title"]
