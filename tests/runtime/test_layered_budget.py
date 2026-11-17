"""Per-event and per-day budgets (phase-3.md §3e) on LLM calls and tokens, under the run caps."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime

import pytest

from harness.core.budget import BudgetMeter
from harness.core.models import Budget
from harness.runtime.budget import LayeredBudgetMeter
from harness.store import LLMCallRecord

D1, D2 = date(2026, 11, 2), date(2026, 11, 3)


def meter(**kw: int) -> LayeredBudgetMeter:
    base = dict(
        per_event=1_000,
        per_day=5_000,
        max_llm_calls_per_event=3,
        max_llm_calls_per_day=5,
        max_llm_calls_per_run=8,
        max_tokens_per_run=20_000,
    )
    return LayeredBudgetMeter(Budget(**(base | kw)))


def spend(m: LayeredBudgetMeter, n: int, tokens: int = 10) -> int:
    done = 0
    for _ in range(n):
        if not m.try_acquire_call():
            break
        m.record_usage(tokens, 0)
        done += 1
    return done


def test_it_is_a_budget_meter() -> None:
    assert isinstance(meter(), BudgetMeter)


def test_new_budget_fields_have_defaults() -> None:
    b = Budget()
    assert b.max_llm_calls_per_event == 20 and b.max_llm_calls_per_day == 300
    with pytest.raises(ValueError, match="max_llm_calls_per_event"):
        Budget(max_llm_calls_per_event=10, max_llm_calls_per_day=5)


def test_the_event_cap_on_calls() -> None:
    m = meter()
    m.start_day(D1)
    m.start_event("evt_a")
    assert spend(m, 10) == 3 and m.usage().reason == "max_llm_calls_per_event"
    m.start_event("evt_b")
    assert spend(m, 10) == 2 and m.usage().reason == "max_llm_calls_per_day"  # 5 a day
    assert m.day_exhausted


def test_the_event_cap_on_tokens() -> None:
    m = meter()
    m.start_day(D1)
    m.start_event("evt_a")
    assert spend(m, 3, tokens=600) == 2  # 1,200 >= 1,000 after two calls
    assert m.usage().reason == "per_event" and not m.day_exhausted


def test_the_day_cap_on_tokens_and_the_reset() -> None:
    m = meter(max_llm_calls_per_event=5, max_llm_calls_per_day=10, max_llm_calls_per_run=20)
    m.start_day(D1)
    m.start_event("evt_a")
    assert spend(m, 5, tokens=900) == 2  # event cap first: 1,800 >= 1,000
    for e in ("evt_b", "evt_c"):
        m.start_event(e)
        spend(m, 2, tokens=900)
    assert m.day_exhausted and m.usage().reason == "per_day"
    m.start_day(D2)
    m.start_event("evt_d")
    assert not m.day_exhausted and spend(m, 1) == 1


def test_outside_an_event_only_the_day_and_run_caps_apply() -> None:
    m = meter(max_llm_calls_per_day=6)
    m.start_day(D1)
    assert spend(m, 10) == 6  # the initial pass: no event cap
    m.end_event()


def test_the_run_cap_wins_over_a_fresh_day() -> None:
    m = meter()
    m.start_day(D1)
    spend(m, 5)
    m.start_day(D2)
    assert spend(m, 5) == 3 and m.usage().reason == "max_llm_calls_per_run"


def test_usage_reports_the_tightest_remainder() -> None:
    m = meter()
    m.start_day(D1)
    m.start_event("evt_a")
    spend(m, 1, tokens=100)
    u = m.usage()
    assert u.llm_calls == 1 and u.calls_remaining == 2  # event: 3 - 1
    assert u.tokens_remaining == 900  # event: 1,000 - 100
    scoped = m.scoped()
    assert scoped["day"]["calls"] == 1 and scoped["event"]["tokens"] == 100


def _rec(at: datetime, tin: int | None, tout: int | None) -> LLMCallRecord:
    return LLMCallRecord(
        run_id="r",
        role="planner",
        backend="fake",
        latency_ms=1.0,
        ok=True,
        tokens_in=tin,
        tokens_out=tout,
        created_at=at,
    )


def test_rebuilt_from_the_call_log() -> None:
    calls = [
        _rec(datetime(2026, 11, 2, 5, tzinfo=UTC), 10, 5),
        _rec(datetime(2026, 11, 3, 5, tzinfo=UTC), 20, 5),
        _rec(datetime(2026, 11, 3, 6, tzinfo=UTC), None, None),
    ]
    m = LayeredBudgetMeter.rebuilt(meter().budget, calls, day=D2)
    u = m.usage()
    assert (u.llm_calls, u.tokens_in, u.tokens_out, u.tokens_unreported) == (3, 30, 10, 1)
    assert m.scoped()["day"] == {"date": "2026-11-03", "calls": 2, "tokens": 25}


def test_concurrent_reservations_never_pass_the_event_cap() -> None:
    m = meter(max_llm_calls_per_event=4, max_llm_calls_per_day=50, max_llm_calls_per_run=50)
    m.start_day(D1)
    m.start_event("evt_a")
    got: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        ok = m.try_acquire_call()
        with lock:
            got.append(ok)
        if ok:
            m.record_usage(1, 1)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(got) == 4


def test_run_exhausted_is_separate_from_the_day() -> None:
    m = meter()
    m.start_day(D1)
    spend(m, 5)
    assert m.day_exhausted and not m.run_exhausted
    m.start_day(D2)
    spend(m, 5)
    assert m.run_exhausted and not m.day_exhausted  # 8 run calls; 3 today
