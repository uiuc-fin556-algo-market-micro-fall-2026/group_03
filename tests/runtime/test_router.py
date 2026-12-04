"""Event router (phase-3.md §3b; docs/decisions.md "Router and bus").

Debounce: a ``market_move`` is merged into the last handled move on the same driver when its
window overlaps the chain's latest window, it goes the same way, and its ``p_after`` is less than
``min_move_pts`` from the handled move's ``p_after``. Dedupe: a document already handled, or an
event already routed, is dropped. Classify and context are deterministic and never read past the
event's step time.
"""

from __future__ import annotations

import itertools
import random
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from runtime_samples import (
    T0,
    H,
    StubData,
    StubMarkets,
    beat,
    contract,
    doc,
    edit,
    hour,
    markets_for_world,
    move,
    resolution,
    world,
)

from harness.core.budget import BudgetUsage
from harness.core.models import (
    ActorProfile,
    Event,
    Forecast,
    ImpactEstimate,
    TriggerRules,
)
from harness.runtime.detector import MarketMoveDetector
from harness.runtime.router import Router, natural_key
from harness.runtime.sources import DriverRef, iso
from harness.store import RunStore

RULES = TriggerRules()  # 5 points, window 1h, debounce 30m
RUN = "run_1"
SCN = "scn_test"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[RunStore]:
    s = RunStore.open(tmp_path / "store.sqlite", scenario_id=SCN)
    world(s)
    try:
        yield s
    finally:
        s.close()


_runs = itertools.count(1)


def router(
    store: RunStore,
    markets: StubMarkets | None = None,
    *,
    run_id: str | None = None,
    rules: TriggerRules = RULES,
    **kw: object,
) -> Router:
    """A router on the test store. Without ``run_id`` each call is a separate run, so tests may
    route events the bus never stored; the rebuild test passes one run id and stores them."""
    return Router(
        store,
        StubData(markets or markets_for_world()),  # type: ignore[arg-type]
        run_id=run_id or f"run_{next(_runs)}",
        rules=rules,
        **kw,  # type: ignore[arg-type]
    )


def statuses(r: Router, events: list[Event]) -> list[tuple[str, str | None]]:
    return [(x.status, x.merged_into) for x in (r.route(e) for e in events)]


# ------------------------------------------------------------------ debounce


def test_a_single_move_is_handled_and_logged(store: RunStore) -> None:
    e = move("C", 10, 0.40, 0.47)
    out = router(store).route(e)
    assert out.status == "handled" and out.merged_into is None and out.event == e
    [rec] = store.logs.routes()
    assert rec.event_id == e.id and rec.status == "handled" and rec.created_at == e.created_at
    assert rec.tags == list(out.tags) and rec.context == out.context


def test_a_gradual_move_seen_on_several_steps_is_one_event(store: RunStore) -> None:
    first = move("C", 10, 0.40, 0.46)
    later = [move("C", 11, 0.42, 0.48), move("C", 12, 0.44, 0.50)]
    r = router(store)
    assert statuses(r, [first, *later]) == [
        ("handled", None),
        ("merged", first.id),
        ("merged", first.id),  # chained: overlaps the previous merged window
    ]
    merged = store.logs.routes(status="merged")
    assert [m.event_id for m in merged] == [e.id for e in later]
    assert all(m.reason and first.id in m.reason for m in merged)


def test_a_move_a_full_threshold_further_is_a_new_event(store: RunStore) -> None:
    first = move("C", 10, 0.40, 0.46)
    small = move("C", 11, 0.42, 0.50)  # 4 points past the handled p_after
    big = move("C", 12, 0.45, 0.51)  # 5 points past it: new information
    assert statuses(router(store), [first, small, big]) == [
        ("handled", None),
        ("merged", first.id),
        ("handled", None),
    ]


def test_a_reversal_is_never_merged(store: RunStore) -> None:
    up = move("C", 10, 0.40, 0.46)
    down = move("C", 11, 0.47, 0.42)
    assert statuses(router(store), [up, down]) == [("handled", None), ("handled", None)]


def test_a_later_move_that_does_not_overlap_is_a_new_event(store: RunStore) -> None:
    first = move("C", 10, 0.40, 0.46)
    gap = move("C", 12, 0.44, 0.49, span_h=1.5)  # window starts at 10:30 > 10:00
    touching = move("C", 13.5, 0.44, 0.49, span_h=1.5)  # starts exactly at 12:00: no overlap
    assert statuses(router(store), [first, gap, touching]) == [
        ("handled", None),
        ("handled", None),
        ("handled", None),
    ]


def test_moves_on_different_drivers_are_never_merged(store: RunStore) -> None:
    c, d = move("C", 10, 0.40, 0.46), move("D", 10.5, 0.60, 0.66)
    assert statuses(router(store), [c, d]) == [("handled", None), ("handled", None)]


def test_merged_events_carry_no_tags_or_context(store: RunStore) -> None:
    r = router(store)
    r.route(move("C", 10, 0.40, 0.46))
    out = r.route(move("C", 11, 0.42, 0.48))
    assert out.status == "merged" and out.tags == () and out.context == {}


def test_a_steady_trend_through_the_real_detector(store: RunStore) -> None:
    """3a reports a gradual move on consecutive steps; the router turns it into few events."""
    rules = TriggerRules(window=timedelta(hours=3))  # 2.5 pts/h over 3h: 7.5 pts per window
    m = StubMarkets(contracts=[contract("C", "VENUE_A")])
    m.add_series("C", "VENUE_A", [0.30] * 8 + [0.30 + 0.025 * i for i in range(1, 13)] + [0.60] * 8)
    det = MarketMoveDetector(StubData(m), [DriverRef("C", "VENUE_A")], rules)  # type: ignore[arg-type]
    raw = [e for h in range(28) for e in det.poll(hour(h), hour(h + 1))]
    assert len(raw) >= 6  # the detector repeats on every step of the trend
    r = router(store, m, rules=rules)
    out = [r.route(e) for e in raw]
    handled = [x for x in out if x.status == "handled"]
    assert 1 <= len(handled) < len(raw)
    ps = [x.event.payload["p_after"] for x in handled]
    assert all(b - a >= 0.05 - 1e-9 for a, b in zip(ps, ps[1:], strict=False))
    ids = {x.event.id for x in handled}
    assert all(x.merged_into in ids for x in out if x.status == "merged")


# ------------------------------------------------------------------ dedupe


def test_a_document_already_handled_is_dropped(store: RunStore) -> None:
    r = router(store)
    first = doc("doc_9", 3, ["alice"])
    again = doc("doc_9", 4, ["alice"], event_id="evt_new_source_doc_9_copy")
    a, b = r.route(first), r.route(again)
    assert a.status == "handled"
    assert b.status == "dropped" and b.reason and "doc_9" in b.reason and first.id in b.reason
    assert r.route(doc("doc_10", 4, ["alice"])).status == "handled"


def test_an_event_routed_twice_is_dropped_the_second_time(store: RunStore) -> None:
    r = router(store)
    e = move("C", 10, 0.40, 0.46)
    assert r.route(e).status == "handled"
    again = r.route(e)
    assert again.status == "dropped" and again.reason and "already routed" in again.reason
    assert [x.status for x in store.logs.routes(event_id=e.id)] == ["handled", "dropped"]


def _sequence() -> list[Event]:
    return [
        move("C", 10, 0.40, 0.46),
        doc("doc_1", 10.2, ["alice"]),
        move("C", 11, 0.42, 0.48),
        move("D", 11, 0.60, 0.53),
        doc("doc_1", 11.5, ["alice"], event_id="evt_new_source_doc_1_b"),
        move("C", 12, 0.44, 0.52),
        beat(12),
        move("C", 13, 0.46, 0.53),
        move("D", 13, 0.55, 0.49),
    ]


def test_a_router_rebuilt_from_the_store_decides_the_same(tmp_path: Path) -> None:
    """Resume safety: the router's memory comes from the store, not from the Python object."""
    events = _sequence()
    with RunStore.open(tmp_path / "a.sqlite", scenario_id=SCN) as a:
        world(a)
        r = router(a, run_id=RUN)
        for e in events:
            a.objects.put(e)
            r.route(e)
        straight = a.logs.routes()
    with RunStore.open(tmp_path / "b.sqlite", scenario_id=SCN) as b:
        world(b)
        r = router(b, run_id=RUN)  # a fresh router after events 3 and 6
        for e in events[:3]:
            b.objects.put(e)
            r.route(e)
        r = router(b, run_id=RUN)
        for e in events[3:6]:
            b.objects.put(e)
            r.route(e)
        r = router(b, run_id=RUN)
        for e in events[6:]:
            b.objects.put(e)
            r.route(e)
        resumed = b.logs.routes()
    assert resumed == straight
    assert [x.status for x in straight] == [
        "handled",
        "handled",
        "merged",
        "handled",
        "dropped",
        "handled",
        "handled",
        "merged",
        "handled",
    ]


def test_rebuild_needs_the_routed_events_in_the_store(store: RunStore) -> None:
    """The bus stores every event before routing; a route without its event is a broken store."""
    router(store, run_id=RUN).route(move("C", 10, 0.40, 0.46))  # event not stored
    with pytest.raises(LookupError, match="evt_market_move_C"):
        router(store, run_id=RUN)


# ------------------------------------------------------------------ classify


def test_market_move_tags_the_targets_that_depend_on_the_driver(store: RunStore) -> None:
    r = router(store)
    c = r.route(move("C", 10, 0.40, 0.46))
    assert c.tags == ("aggregator:tgt_a", "aggregator:tgt_c")  # yes and no outcomes of C
    assert c.context["targets"] == ["tgt_a", "tgt_c"] and c.context["targets_fallback"] is False
    d = r.route(move("D", 10, 0.60, 0.66))
    assert d.tags == ("aggregator:tgt_b",)


def test_a_driver_without_estimates_falls_back_to_every_target(store: RunStore) -> None:
    e = router(store).route(move("E", 10, 0.50, 0.56))
    assert e.tags == ("aggregator:tgt_a", "aggregator:tgt_b", "aggregator:tgt_c")
    assert e.context["targets_fallback"] is True


def test_resolution_tags_like_a_move(store: RunStore) -> None:
    out = router(store).route(resolution("D", 20))
    assert out.status == "handled" and out.tags == ("aggregator:tgt_b",)


def test_new_source_tags_the_stance_researcher_of_known_actors(store: RunStore) -> None:
    out = router(store).route(doc("doc_1", 3, ["bob", "alice"]))
    assert out.tags == ("stance_researcher:act_alice",)
    assert out.context["actors"] == ["act_alice"]
    assert out.context["ignored_actors"] == ["bob"]
    assert out.context["targets"] == ["tgt_b"]  # est_2 cites a claim about Alice


def test_new_source_with_no_profiled_actor_wakes_no_role(store: RunStore) -> None:
    """Known gap (docs/decisions.md): company news without a profiled actor is handled, untagged."""
    out = router(store).route(doc("doc_1", 3, ["acme_corp"]))
    assert out.status == "handled" and out.tags == ()
    assert out.context["ignored_actors"] == ["acme_corp"]


def test_with_doc_coverage_an_unnamed_document_goes_to_one_researcher(store: RunStore) -> None:
    """7c v2.1 stance_doc_coverage: picked by doc id, so the same document always goes to the
    same researcher; a document naming a profiled actor is routed as before."""
    from harness.runtime.router import coverage_researcher

    out = router(store, unassigned_docs=True).route(doc("doc_1", 3, ["acme_corp"]))
    assert out.status == "handled" and len(out.tags) == 1
    pick = out.context["coverage_assignment"]
    assert out.tags == (f"stance_researcher:{pick}",)
    assert pick == coverage_researcher("doc_1", ["act_alice"])
    named = router(store, unassigned_docs=True).route(doc("doc_2", 3, ["alice"]))
    assert named.tags == ("stance_researcher:act_alice",)
    assert "coverage_assignment" not in named.context


def test_coverage_researcher_spreads_documents() -> None:
    from harness.runtime.router import coverage_researcher

    ids = ["act_a", "act_b", "act_c"]
    picks = [coverage_researcher(f"doc_{i}", ids) for i in range(60)]
    assert set(picks) == set(ids)
    assert picks == [coverage_researcher(f"doc_{i}", ids) for i in range(60)]


def test_heartbeat_tags_the_oldest_estimate(store: RunStore) -> None:
    out = router(store).route(beat(24))
    # est_3 is the world's runtime placeholder: a pending cell, tagged too (phase 5g)
    assert out.tags == ("impact_analyst:est_1", "pending_cell:out_C_no|tgt_c")
    assert out.context["oldest_estimate"] == {
        "id": "est_1",
        "version": 1,
        "outcome_id": "out_C_yes",
        "target_id": "tgt_a",
        "created_at": iso(T0),
    }
    assert out.context["targets"] == ["tgt_a", "tgt_c"]


def oldest_tag(out: Any) -> str:
    [tag] = [t for t in out.tags if t.startswith("impact_analyst:")]
    return str(tag)


def test_heartbeat_sees_only_estimates_visible_at_its_time(store: RunStore) -> None:
    newer = store.objects.get("est_1")
    assert isinstance(newer, ImpactEstimate)
    store.objects.put(newer.next_version(created_at=hour(5), mean=0.02))
    assert oldest_tag(router(store).route(beat(3))) == "impact_analyst:est_1"  # v1 at T0 is oldest
    out = router(store).route(beat(6))
    assert oldest_tag(out) == "impact_analyst:est_2"  # est_1 v2 (5h) is now newer than est_2 (1h)


def test_heartbeats_visit_tied_estimates_in_numeric_order(tmp_path: Path) -> None:
    """Phase 5g: 13 analysts' estimates written at one time (the opening pass). Each heartbeat
    refreshes the one it picks (a new version at its time); they come up #1, #2, ..., #13, never
    #1, #10, #11, #12, #13, #2 as text order would have it."""
    with RunStore.open(tmp_path / "s.sqlite", scenario_id=SCN) as s:
        world(s)
        e = s.objects.get("est_1")  # the world's est_2 / est_3 are newer than T0 already
        assert isinstance(e, ImpactEstimate)
        s.objects.put(e.next_version(created_at=T0 + timedelta(minutes=30)))
        for n in range(13, 0, -1):
            s.objects.put(
                ImpactEstimate(
                    id=f"est_impact_analyst-{n}_out_C_yes_tgt_a",
                    created_at=T0,
                    created_by=f"impact_analyst#{n}",
                    outcome_id="out_C_yes",
                    target_id="tgt_a",
                    status="no_detectable_effect",
                    horizon=timedelta(days=1),
                    method="test",
                )
            )
        seen = []
        for day in range(1, 14):
            out = router(s).route(beat(day))
            est_id = oldest_tag(out).split(":", 1)[1]
            seen.append(int(est_id.split("-")[1].split("_")[0]))
            est = s.objects.get(est_id)
            assert isinstance(est, ImpactEstimate)
            s.objects.put(est.next_version(created_at=hour(day) + timedelta(minutes=1)))
        assert seen == list(range(1, 14))


def test_natural_key_orders_numbers_as_numbers() -> None:
    ids = ["est_a-10_x", "est_a-6_x", "est_a-1_x", "est_a-12_x", "est_a-2_y", "est_a-2_x"]
    assert sorted(ids, key=natural_key) == [
        "est_a-1_x",
        "est_a-2_x",
        "est_a-2_y",
        "est_a-6_x",
        "est_a-10_x",
        "est_a-12_x",
    ]


def test_user_edit_tags_the_planner(store: RunStore) -> None:
    out = router(store).route(edit(5))
    assert out.tags == ("planner",)
    assert out.context["targets"] == ["tgt_a", "tgt_b", "tgt_c"]


@settings(max_examples=25, deadline=None)
@given(st.permutations(["alice", "bob", "carol", "acme"]), st.integers(0, 2**31))
def test_classification_does_not_depend_on_input_order(actors: list[str], seed: int) -> None:
    import tempfile

    with (
        tempfile.TemporaryDirectory() as d,
        RunStore.open(Path(d) / "s.sqlite", scenario_id=SCN) as s,
    ):
        world(s)
        s.objects.put(ActorProfile(id="act_carol", created_at=T0, name="Carol", kind="person"))
        out = router(s).route(doc("doc_1", 3, actors))
        shuffled = list(actors)
        random.Random(seed).shuffle(shuffled)
        again = router(s).route(doc("doc_2", 3, shuffled))
    assert out.tags == ("stance_researcher:act_alice", "stance_researcher:act_carol")
    assert again.tags == out.tags
    assert out.context["ignored_actors"] == ["acme", "bob"]
    assert again.context == out.context


# ------------------------------------------------------------------ context


def test_context_has_probabilities_and_recent_moves(store: RunStore) -> None:
    out = router(store).route(move("C", 10, 0.40, 0.46))
    ctx = out.context
    assert ctx["as_of"] == iso(hour(10))
    assert ctx["probabilities"]["C"] == pytest.approx(0.50)  # series: 0.40 + 0.01 * hour
    assert ctx["probabilities"]["D"] == pytest.approx(0.60)
    assert ctx["probabilities"]["E"] is None  # no quotes
    assert ctx["delta_pts"]["C"] == {"window": pytest.approx(1.0), "day": None}  # no quote 24h ago
    assert ctx["delta_pts"]["E"] == {"window": None, "day": None}
    later = router(store).route(move("C", 30, 0.60, 0.66))
    assert later.context["delta_pts"]["C"]["day"] == pytest.approx(24.0)


def test_context_shows_the_latest_forecast_visible_at_event_time(store: RunStore) -> None:
    base = dict(scenario_id=SCN, target_id="tgt_a", status="pending")
    f1 = Forecast(id="fct_tgt_a", created_at=T0, as_of=T0, **base)  # type: ignore[arg-type]
    store.objects.put(f1)
    store.objects.put(
        f1.next_version(
            created_at=hour(5),
            as_of=hour(5),
            status="estimated",
            mean=0.01,
            ci_low=0.0,
            ci_high=0.02,
            ci_level=0.8,
        )
    )
    early = router(store).route(move("C", 3, 0.40, 0.46)).context["forecasts"]
    assert early == {
        "tgt_a": {"id": "fct_tgt_a", "version": 1, "status": "pending", "mean": None},
        "tgt_c": None,
    }
    late = router(store).route(move("C", 8, 0.40, 0.46)).context["forecasts"]
    assert late["tgt_a"] == {"id": "fct_tgt_a", "version": 2, "status": "estimated", "mean": 0.01}


def test_context_never_reads_past_the_event_time(store: RunStore) -> None:
    m = markets_for_world()
    r = router(store, m)
    for e in _sequence() + [edit(14), resolution("C", 15)]:
        m.as_of_calls.clear()
        out = r.route(e)
        if out.status == "handled":
            assert m.as_of_calls, e.id  # handled events read the market for their context
        assert all(t <= e.created_at for t in m.as_of_calls), e.id


def test_context_carries_the_budget_left(store: RunStore) -> None:
    usage = BudgetUsage(
        llm_calls=3,
        tokens_in=100,
        tokens_out=20,
        tokens_unreported=0,
        calls_remaining=7,
        tokens_remaining=880,
        reason=None,
    )
    out = router(store, budget=lambda: usage).route(edit(5))
    assert out.context["budget"] == {
        "llm_calls": 3,
        "calls_remaining": 7,
        "tokens_remaining": 880,
        "exhausted": None,
    }
    assert router(store).route(beat(6)).context["budget"] is None


def test_records_are_json_native_and_round_trip(store: RunStore) -> None:
    r = router(store)
    for e in _sequence():
        r.route(e)
    again = store.logs.routes()
    assert [x.model_dump() for x in again] == [
        type(x).model_validate_json(x.model_dump_json()).model_dump() for x in again
    ]


# ------------------------------------------------------------------ on the mini fixture


def test_mini_fixture_moves_route_cleanly(tmp_path: Path) -> None:
    from harness.agents.setup import set_up
    from harness.core.scenario_config import load_scenario
    from harness.data.filestore import FileStoreAdapter
    from harness.synthetic.configs import MINI

    repo = Path(__file__).resolve().parents[2]
    cfg = load_scenario(
        repo / "tests/fixtures/scenarios/mini_synthetic.yaml", created_at=MINI.start
    )
    data = FileStoreAdapter(repo / cfg.dataset)
    with RunStore.open(tmp_path / "s.sqlite", scenario_id=cfg.scenario.id) as s:
        setup = set_up(cfg, data=data, store=s.objects, as_of=MINI.start)
        drivers = [DriverRef(m.contract_id, m.venue) for m in setup.driver_markets]
        det = MarketMoveDetector(data, drivers, cfg.scenario.trigger_rules)
        r = Router(s, data, run_id=RUN, rules=cfg.scenario.trigger_rules)
        now, out = MINI.start, []
        while now < MINI.end:
            for e in det.poll(now, now + H):
                s.objects.put(e)
                out.append(r.route(e))
            now += H
        assert out, "the planted debate jump should give at least one market_move"
        handled = {x.event.id: x for x in out if x.status == "handled"}
        assert handled
        for x in out:
            if x.status == "merged":
                into = handled[x.merged_into]  # type: ignore[index]
                assert into.event.payload["contract_id"] == x.event.payload["contract_id"]
            else:
                assert x.status == "handled"
                assert x.tags and all(t.startswith("aggregator:tgt_") for t in x.tags)
                assert x.context["targets_fallback"] is True  # no estimates yet: all targets
