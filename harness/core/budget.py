"""Budget meter: counts LLM calls and tokens of one run against the ``Budget`` caps.

Plain, thread-safe code. The runner calls :meth:`BudgetMeter.try_acquire_call` **before** every
LLM call (concurrent role instances share one meter) and :meth:`BudgetMeter.record_usage` after.

A call slot is reserved atomically, so the call cap is never exceeded. Tokens are known only
after a call, so the token cap can be overshot by at most the calls in flight; once it is reached
no new call starts. Usage a backend did not report is counted in ``tokens_unreported``, never
as zero tokens spent silently. Phase 3 adds per-event and per-day accounting.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from harness.core.models import Budget


@dataclass(frozen=True)
class BudgetUsage:
    llm_calls: int
    tokens_in: int
    tokens_out: int
    tokens_unreported: int  # calls whose backend reported no token counts
    calls_remaining: int
    tokens_remaining: int
    reason: str | None  # the cap that is exhausted, or None

    @property
    def exhausted(self) -> bool:
        return self.reason is not None


class BudgetMeter:
    def __init__(self, budget: Budget) -> None:
        self.budget = budget
        self._lock = threading.Lock()
        self._calls = 0
        self._recorded = 0
        self._tokens_in = 0
        self._tokens_out = 0
        self._unreported = 0

    @property
    def max_steps_per_role(self) -> int:
        return self.budget.max_steps_per_role

    @property
    def current_event(self) -> str | None:
        """The event being handled, for the call log (phase 4e); a plain meter has none."""
        return None

    def _reason(self) -> str | None:
        if self._calls >= self.budget.max_llm_calls_per_run:
            return "max_llm_calls_per_run"
        if self._tokens_in + self._tokens_out >= self.budget.max_tokens_per_run:
            return "max_tokens_per_run"
        return None

    def try_acquire_call(self) -> bool:
        """Reserve one LLM call. ``False`` (and nothing reserved) when a cap is exhausted."""
        with self._lock:
            if self._reason() is not None:
                return False
            self._calls += 1
            return True

    def record_usage(self, tokens_in: int | None, tokens_out: int | None) -> None:
        """Record the tokens of a call reserved with :meth:`try_acquire_call`."""
        if (tokens_in is not None and tokens_in < 0) or (tokens_out is not None and tokens_out < 0):
            raise ValueError("token counts must not be negative")
        with self._lock:
            if self._recorded >= self._calls:
                raise RuntimeError("record_usage without a matching try_acquire_call")
            self._recorded += 1
            if tokens_in is None and tokens_out is None:
                self._unreported += 1
            self._tokens_in += tokens_in or 0
            self._tokens_out += tokens_out or 0

    def usage(self) -> BudgetUsage:
        with self._lock:
            spent = self._tokens_in + self._tokens_out
            return BudgetUsage(
                llm_calls=self._calls,
                tokens_in=self._tokens_in,
                tokens_out=self._tokens_out,
                tokens_unreported=self._unreported,
                calls_remaining=max(0, self.budget.max_llm_calls_per_run - self._calls),
                tokens_remaining=max(0, self.budget.max_tokens_per_run - spent),
                reason=self._reason(),
            )
