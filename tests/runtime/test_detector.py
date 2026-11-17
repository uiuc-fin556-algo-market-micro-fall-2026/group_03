"""Market-move detector (phase-3.md §3a; docs/decisions.md "Event sources and detector").

Rule at step time t, with W = window and D = debounce, on the venue of record's mid:
(a) |p(t-D) - p(t-D-W)| >= min_move_pts            (it moved)
(b) |p(t) - p(t-D-W)| >= min_move_pts, same sign   (it persisted past the debounce)
(c) volume over (t-D-W, t] >= liquidity_floor      (not a thin-book blip)
(d) not the unwinding of an unconfirmed move in the other direction just before.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from runtime_samples import H, StubData, StubMarkets, contract, hour

from harness.core.models import TriggerRules
from harness.data.filestore import FileStoreAdapter
from harness.runtime.detector import MarketMoveDetector
from harness.runtime.sources import DriverRef

RULES = TriggerRules()  # 5 points, window 1h, debounce 30m, no liquidity floor
A = DriverRef("C", "VENUE_A")


def walk(det: MarketMoveDetector, start: float, end: float) -> list:  # type: ignore[type-arg]
    events = []
    h = start
    while h < end:
        events += det.poll(hour(h), hour(h + 1))
        h += 1
    return events


def market(mids: list[float], **kw: object) -> StubMarkets:
    m = StubMarkets(contracts=[contract("C", "VENUE_A"), contract("C", "VENUE_B")])
    m.add_series("C", "VENUE_A", mids, **kw)  # type: ignore[arg-type]
    return m


def detector(m: StubMarkets, rules: TriggerRules = RULES) -> MarketMoveDetector:
    return MarketMoveDetector(StubData(m), [A], rules)  # type: ignore[arg-type]


# ------------------------------------------------------------------ the rule


def test_one_jump_gives_exactly_one_event_with_its_payload() -> None:
    m = market([0.50] * 5 + [0.56] * 5)  # jump lands at hour 5
    events = walk(detector(m), 0, 9)
    [e] = events
    assert e.kind == "market_move" and e.occurred_at == hour(6)
    assert e.id == "evt_market_move_C_20261102T060000Z"
    p = e.payload
    assert (p["contract_id"], p["venue"]) == ("C", "VENUE_A")
    assert p["p_before"] == pytest.approx(0.50) and p["p_after"] == pytest.approx(0.56)
    assert p["delta_pts"] == pytest.approx(6.0)
    assert p["detected_at"] == "2026-11-02T05:30:00Z"
    assert p["window_start"] == "2026-11-02T04:30:00Z" and p["window_end"] == "2026-11-02T06:00:00Z"
    assert p["spread"] == pytest.approx(0.02) and p["volume"] == pytest.approx(200.0)
    assert json.loads(json.dumps(p)) == p


def test_exactly_at_the_threshold_triggers_and_just_below_does_not() -> None:
    assert len(walk(detector(market([0.50] * 5 + [0.55] * 5)), 0, 9)) == 1
    assert walk(detector(market([0.50] * 5 + [0.549] * 5)), 0, 9) == []


def test_downward_moves_count() -> None:
    [e] = walk(detector(market([0.60] * 5 + [0.50] * 5)), 0, 9)
    assert e.payload["delta_pts"] == pytest.approx(-10.0)


def test_a_spike_that_reverts_gives_nothing() -> None:
    m = market([0.50] * 5 + [0.58] + [0.50] * 5)  # up at hour 5, back at hour 6
    assert walk(detector(m), 0, 10) == []


def test_a_real_move_followed_by_a_real_reversal_gives_two_events() -> None:
    m = market([0.50] * 5 + [0.58] * 4 + [0.50] * 5)  # up at 5, back down at 9
    events = walk(detector(m), 0, 13)
    assert [round(e.payload["delta_pts"]) for e in events] == [8, -8]


def test_a_steady_trend_is_reported() -> None:
    m = market([0.40 + 0.06 * i for i in range(8)])  # 6 points every hour
    assert len(walk(detector(m), 0, 7)) >= 1


def test_low_volume_is_suppressed_by_the_liquidity_floor() -> None:
    rules = TriggerRules(liquidity_floor=500.0)
    assert walk(detector(market([0.50] * 5 + [0.56] * 5, volume=100.0), rules), 0, 9) == []
    assert len(walk(detector(market([0.50] * 5 + [0.56] * 5, volume=300.0), rules), 0, 9)) == 1


def test_only_the_venue_of_record_counts() -> None:
    m = market([0.50] * 10)
    m.add_series("C", "VENUE_B", [0.50] * 5 + [0.70] * 5)
    assert walk(detector(m), 0, 9) == []


def test_cross_venue_gap_is_reported() -> None:
    m = market([0.50] * 5 + [0.56] * 5)
    m.add_series("C", "VENUE_B", [0.52] * 10)
    [e] = walk(detector(m), 0, 9)
    assert e.payload["cross_venue_gap"] == pytest.approx(0.04)


def test_no_quotes_and_no_base_price_give_nothing() -> None:
    assert walk(detector(StubMarkets()), 0, 9) == []
    late = StubMarkets(contracts=[contract("C", "VENUE_A")])
    late.add_series("C", "VENUE_A", [0.60, 0.60], start=hour(5))  # no price before the window
    assert walk(detector(late), 0, 9) == []


def test_nothing_after_the_driver_resolves() -> None:
    m = StubMarkets(contracts=[contract("C", "VENUE_A", resolved_at=hour(4))])
    m.add_series("C", "VENUE_A", [0.50] * 5 + [0.95] * 5)
    assert walk(detector(m), 0, 9) == []


def test_window_and_debounce_come_from_the_rules() -> None:
    rules = TriggerRules(window=timedelta(hours=3), debounce=timedelta(hours=1))
    m = market([0.50] * 5 + [0.53, 0.56, 0.59] + [0.59] * 5)  # 9 points over 3 hours
    events = walk(detector(m, rules), 0, 12)
    # A gradual move seen through a long window is reported on consecutive steps; the router
    # (3b) merges market moves on one driver inside the debounce window.
    assert [e.occurred_at for e in events] == [hour(7), hour(8), hour(9)]
    assert walk(detector(m), 0, 12) == []  # with the default 1h window no step sees 5 points
    assert walk(detector(m, rules), 0, 12) == events  # deterministic


# ------------------------------------------------------------------ point in time


def test_never_reads_past_the_clock_and_never_stamps_the_future() -> None:
    m = market([0.50] * 5 + [0.56] * 5)
    det = detector(m)
    for h in range(9):
        before = len(m.as_of_calls)
        events = det.poll(hour(h), hour(h + 1))
        assert all(a <= hour(h + 1) for a in m.as_of_calls[before:])
        for e in events:
            assert e.occurred_at <= hour(h + 1) and e.created_at == hour(h + 1)
            for key in ("detected_at", "window_start", "window_end"):
                assert e.payload[key] <= hour(h + 1).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_backwards_step_is_an_error() -> None:
    with pytest.raises(ValueError):
        detector(market([0.5])).poll(hour(2), hour(1))


# ------------------------------------------------------------------ on synthetic data


FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_dataset"
DRIVERS = [DriverRef(c, "VENUE_A") for c in ("HOUSE_D", "SENATE_D", "GOV_XX")]


def planted_times(config: object) -> list:  # type: ignore[type-arg]
    """Jump and shock times from the generator config (tests may know the planted schedule)."""
    return [j.at for j in config.jump_days] + [s.at for s in config.shock_days]  # type: ignore[attr-defined]


def hourly(data: object, start: object, end: object) -> list:  # type: ignore[type-arg]
    det = MarketMoveDetector(data, DRIVERS, RULES)  # type: ignore[arg-type]
    events, now = [], start
    while now < end:  # type: ignore[operator]
        events += det.poll(now, now + H)  # type: ignore[operator]
        now = now + H  # type: ignore[operator]
    return events


def test_mini_fixture_moves_come_from_planted_jumps_and_shocks() -> None:
    from harness.synthetic.configs import MINI

    data = FileStoreAdapter(FIXTURE)
    events = hourly(data, MINI.start, MINI.end)
    assert events, "the planted debate jump should move at least one driver"
    planted = planted_times(MINI)
    for e in events:
        detected = e.occurred_at - RULES.debounce
        near = [p for p in planted if timedelta(0) <= detected - p <= timedelta(hours=3)]
        assert near, (e.id, e.payload)
    debate = MINI.jump_days[0].at
    assert any(timedelta(0) <= e.occurred_at - debate <= timedelta(hours=3) for e in events)


def test_a_scandal_day_is_detected(tmp_path: Path) -> None:
    from harness.synthetic.config import JumpDay
    from harness.synthetic.configs import MINI
    from harness.synthetic.generator import generate

    scandal = MINI.start + timedelta(hours=20)
    cfg = MINI.model_copy(
        update={
            "jump_days": [JumpDay(at=scandal, kind="scandal", jump_sd={"SENATE_D": 3.0})],
            "shock_days": [],
        }
    )
    generate(cfg, tmp_path / "ds")
    events = hourly(FileStoreAdapter(tmp_path / "ds"), cfg.start, cfg.start + timedelta(hours=40))
    hits = [e for e in events if timedelta(0) <= e.occurred_at - scandal <= timedelta(hours=3)]
    assert any(e.payload["contract_id"] == "SENATE_D" for e in hits), [e.id for e in events]
