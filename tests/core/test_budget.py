"""Budget meter: per-run LLM call and token caps, checked before every LLM call (phase-2.md §2c)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from harness.core.budget import BudgetMeter
from harness.core.models import Budget


def meter(**kw: int) -> BudgetMeter:
    return BudgetMeter(Budget(**kw))


def test_fresh_meter_allows_calls_and_reports_zero_usage() -> None:
    m = meter(max_llm_calls_per_run=3, max_tokens_per_run=1000)
    u = m.usage()
    assert (u.llm_calls, u.tokens_in, u.tokens_out, u.tokens_unreported) == (0, 0, 0, 0)
    assert (u.calls_remaining, u.tokens_remaining) == (3, 1000)
    assert not u.exhausted and u.reason is None


def test_call_cap_is_reached_exactly() -> None:
    m = meter(max_llm_calls_per_run=2)
    assert m.try_acquire_call()
    m.record_usage(10, 5)
    assert m.try_acquire_call()
    m.record_usage(10, 5)
    assert not m.try_acquire_call()
    u = m.usage()
    assert u.llm_calls == 2 and u.exhausted
    assert u.reason == "max_llm_calls_per_run"


def test_token_cap_stops_further_calls() -> None:
    m = meter(max_tokens_per_run=100)
    assert m.try_acquire_call()
    m.record_usage(80, 30)  # one call may overshoot: tokens are known only afterwards
    assert not m.try_acquire_call()
    u = m.usage()
    assert u.tokens_in + u.tokens_out == 110
    assert u.tokens_remaining == 0
    assert u.reason == "max_tokens_per_run"


def test_unreported_tokens_are_counted_as_unknown_not_zero_usage() -> None:
    m = meter()
    m.try_acquire_call()
    m.record_usage(None, None)
    u = m.usage()
    assert u.tokens_unreported == 1
    assert u.tokens_in == 0 and u.tokens_out == 0


def test_record_usage_rejects_negative_tokens() -> None:
    m = meter()
    m.try_acquire_call()
    with pytest.raises(ValueError):
        m.record_usage(-1, 0)


def test_record_without_acquire_is_an_error() -> None:
    with pytest.raises(RuntimeError, match="acquire"):
        meter().record_usage(1, 1)


def test_steps_cap_is_exposed() -> None:
    assert meter(max_steps_per_role=7).max_steps_per_role == 7


def test_concurrent_acquire_never_exceeds_the_call_cap() -> None:
    m = meter(max_llm_calls_per_run=10)
    with ThreadPoolExecutor(max_workers=8) as pool:
        granted = list(pool.map(lambda _: m.try_acquire_call(), range(100)))
    assert granted.count(True) == 10
    assert m.usage().llm_calls == 10
