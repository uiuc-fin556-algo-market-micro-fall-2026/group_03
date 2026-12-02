"""Per-event and per-day LLM budgets for a replay (phase-3.md §3e).

:class:`LayeredBudgetMeter` is a :class:`~harness.core.budget.BudgetMeter`, so every role, the
orchestrator and the reporter use it unchanged through ``ctx.budget``. A call is allowed only
when every active scope has room, checked in this order:

1. the run: ``max_llm_calls_per_run``, ``max_tokens_per_run``;
2. the simulated day (UTC date, :meth:`start_day`): ``max_llm_calls_per_day``, ``per_day``;
3. the event being handled (:meth:`start_event` to :meth:`end_event`):
   ``max_llm_calls_per_event``, ``per_event``. Outside an event (the initial pass) no event cap
   applies.

A call slot is reserved atomically, so call caps are never exceeded; tokens are known only
after a call, so a token cap can be overshot by at most the calls in flight. Run and day totals
can be rebuilt from the ``llm_calls`` log (:meth:`rebuilt`) when a replay resumes.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from harness.core.budget import BudgetMeter, BudgetUsage
from harness.core.models import Budget
from harness.store import LLMCallRecord


class LayeredBudgetMeter(BudgetMeter):
    def __init__(self, budget: Budget) -> None:
        super().__init__(budget)
        self._day: date | None = None
        self._day_calls = 0
        self._day_tokens = 0
        self._event: str | None = None
        self._event_calls = 0
        self._event_tokens = 0

    @classmethod
    def rebuilt(
        cls, budget: Budget, calls: Iterable[LLMCallRecord], *, day: date
    ) -> LayeredBudgetMeter:
        """A meter whose run totals (and ``day``'s totals) come from logged LLM calls."""
        m = cls(budget)
        m._day = day
        for c in calls:
            tokens = (c.tokens_in or 0) + (c.tokens_out or 0)
            m._calls += 1
            m._recorded += 1
            m._tokens_in += c.tokens_in or 0
            m._tokens_out += c.tokens_out or 0
            if c.tokens_in is None and c.tokens_out is None:
                m._unreported += 1
            if c.created_at.date() == day:
                m._day_calls += 1
                m._day_tokens += tokens
        return m

    def set_budget(self, budget: Budget) -> None:
        """An operator's budget change (phase 5e): the new caps apply from the next call; the
        totals so far are kept."""
        self.budget = budget

    # ------------------------------------------------------------------ scopes

    def start_day(self, day: date) -> None:
        with self._lock:
            self._day, self._day_calls, self._day_tokens = day, 0, 0

    def start_event(self, event_id: str) -> None:
        with self._lock:
            self._event, self._event_calls, self._event_tokens = event_id, 0, 0

    def end_event(self) -> None:
        with self._lock:
            self._event = None

    @property
    def current_event(self) -> str | None:
        return self._event

    @property
    def run_exhausted(self) -> bool:
        """A run cap (calls or tokens) is used up: no fresh day brings budget back."""
        with self._lock:
            return super()._reason() is not None

    @property
    def day_exhausted(self) -> bool:
        with self._lock:
            return self._day_reason() is not None

    @property
    def exhausted_run_cap(self) -> str | None:
        """The run cap that is used up (``max_llm_calls_per_run`` / ``max_tokens_per_run``)."""
        with self._lock:
            return super()._reason()

    @property
    def exhausted_day_cap(self) -> str | None:
        """The day cap that is used up (``max_llm_calls_per_day`` / ``per_day``)."""
        with self._lock:
            return self._day_reason()

    # ------------------------------------------------------------------ the checks

    def _day_reason(self) -> str | None:
        b = self.budget
        if self._day_calls >= b.max_llm_calls_per_day:
            return "max_llm_calls_per_day"
        if self._day_tokens >= b.per_day:
            return "per_day"
        return None

    def _event_reason(self) -> str | None:
        if self._event is None:
            return None
        b = self.budget
        if self._event_calls >= b.max_llm_calls_per_event:
            return "max_llm_calls_per_event"
        if self._event_tokens >= b.per_event:
            return "per_event"
        return None

    def _reason(self) -> str | None:
        return super()._reason() or self._day_reason() or self._event_reason()

    def try_acquire_call(self) -> bool:
        with self._lock:
            if self._reason() is not None:
                return False
            self._calls += 1
            self._day_calls += 1
            if self._event is not None:
                self._event_calls += 1
            return True

    def record_usage(self, tokens_in: int | None, tokens_out: int | None) -> None:
        super().record_usage(tokens_in, tokens_out)
        spent = (tokens_in or 0) + (tokens_out or 0)
        with self._lock:
            self._day_tokens += spent
            if self._event is not None:
                self._event_tokens += spent

    # ------------------------------------------------------------------ reports

    def usage(self) -> BudgetUsage:
        base = super().usage()
        b = self.budget
        with self._lock:
            calls = [base.calls_remaining, b.max_llm_calls_per_day - self._day_calls]
            tokens = [base.tokens_remaining, b.per_day - self._day_tokens]
            if self._event is not None:
                calls.append(b.max_llm_calls_per_event - self._event_calls)
                tokens.append(b.per_event - self._event_tokens)
            reason = self._reason()
        return BudgetUsage(
            llm_calls=base.llm_calls,
            tokens_in=base.tokens_in,
            tokens_out=base.tokens_out,
            tokens_unreported=base.tokens_unreported,
            calls_remaining=max(0, min(calls)),
            tokens_remaining=max(0, min(tokens)),
            reason=reason,
        )

    def scoped(self) -> dict[str, Any]:
        with self._lock:
            return {
                "day": {
                    "date": self._day.isoformat() if self._day else None,
                    "calls": self._day_calls,
                    "tokens": self._day_tokens,
                },
                "event": {
                    "id": self._event,
                    "calls": self._event_calls,
                    "tokens": self._event_tokens,
                },
            }
