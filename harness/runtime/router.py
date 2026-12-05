"""Event router (phase-3.md §3b). Plain code: debounce, dedupe, classify, attach context.

``Router.route(event)`` decides one event and logs the decision in ``event_routes``:

- **dropped**: the event id was routed before (a resume re-polled its step), or it is a
  ``new_source`` for a document already handled.
- **merged** (debounce): a ``market_move`` that continues the last handled move on the same
  driver. It continues it when (1) its window ``[window_start, window_end]`` overlaps the window of
  the chain's latest event (the handled move or a move already merged into it), (2) it goes the same
  way, and (3) its ``p_after`` is less than ``min_move_pts`` from the handled move's ``p_after``.
  A trend that goes a full threshold further is new information and is handled again.
- **handled**: everything else. Only handled events get tags and context.

Tags are sorted strings ``<role or component>[:<scope id>]``:

- ``market_move`` / ``resolution`` on driver D -> ``aggregator:<target>`` for every target with a
  current estimate on an outcome involving D; every target when there is none.
- ``new_source`` -> ``stance_researcher:<actor profile>`` for each mentioned actor that has a
  profile. Others are listed in ``ignored_actors`` (known gap: docs/decisions.md "Router and bus").
- ``heartbeat`` -> ``pending_cell:<outcome>|<target>`` for each pending cell with heartbeat
  attempts left (phase 5g, :mod:`harness.runtime.pending`), and ``impact_analyst:<estimate>`` for
  the oldest current estimate (runtime placeholders left out): the least recently refreshed, ties
  in numeric order of the id (:func:`refresh_order`). The context lists ``pending_cells`` and the
  cells whose attempts are used up (``pending_exhausted``).
- ``user_edit`` -> ``planner``.

Context is read at the event's step time ``created_at`` (never later than the clock), from the
store as it was then and from the market data at that ``as_of``. The router's memory (routed ids,
handled documents, open move chains) is rebuilt from ``event_routes`` and the stored events when
it is created, so a resumed run decides exactly like an uninterrupted one.
See docs/decisions.md "Router and bus".
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Any

from harness.agents.planner import actor_profile_id
from harness.agents.probabilities import driver_probabilities
from harness.core.budget import BudgetUsage
from harness.core.models import (
    ActorProfile,
    Claim,
    DriverMarket,
    Event,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    Outcome,
    TriggerRules,
)
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.runtime.pending import is_placeholder, pending_cells
from harness.runtime.sources import iso
from harness.store import RouteRecord, RunStore, StoreView
from harness.store.logs import RouteStatus

RECENT_DAY = timedelta(hours=24)  # ASSUMPTION: "recent Δp" = over the trigger window and 24h
_EPS = 1e-9


@dataclass(frozen=True)
class RoutedEvent:
    event: Event
    status: RouteStatus
    tags: tuple[str, ...] = ()
    context: dict[str, Any] = field(default_factory=dict)
    merged_into: str | None = None
    reason: str | None = None

    def record(self, run_id: str) -> RouteRecord:
        return RouteRecord(
            run_id=run_id,
            event_id=self.event.id,
            kind=self.event.kind,
            status=self.status,
            merged_into=self.merged_into,
            reason=self.reason,
            tags=list(self.tags),
            context=self.context,
            created_at=self.event.created_at,
        )


@dataclass
class _Chain:
    """The last handled move on one driver, and how far its merged followers reach."""

    handled_id: str
    sign: int
    p_after: float
    window_end: datetime


def coverage_researcher(doc_id: str, profile_ids: list[str]) -> str:
    """The actor profile whose researcher reads a document that names no profiled actor."""
    h = int.from_bytes(sha256(doc_id.encode("utf-8")).digest()[:8], "big")
    return profile_ids[h % len(profile_ids)]


def _parse(value: str) -> datetime:
    return ensure_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


_DIGITS = re.compile(r"(\d+)")


def natural_key(text: str) -> tuple[tuple[int, int | str], ...]:
    """``"a-10_x"`` after ``"a-6_x"``: runs of digits compare as numbers, the rest as text."""
    return tuple((1, int(p)) if p.isdigit() else (0, p) for p in _DIGITS.split(text) if p)


def refresh_order(est: ImpactEstimate) -> tuple[datetime, tuple[tuple[int, int | str], ...]]:
    """The heartbeat's order (phase 5g): least recently refreshed first (the current version's
    ``created_at``); ties in numeric order of the id, so ``impact_analyst-6`` comes before
    ``impact_analyst-10`` (ids compared as text put ``-10`` .. ``-12`` before ``-2``; in the
    stage 2a run 14 heartbeats never reached ``-6``)."""
    return est.created_at, natural_key(est.id)


class Router:
    def __init__(
        self,
        store: RunStore,
        data: DataSource,
        *,
        run_id: str,
        rules: TriggerRules,
        budget: Callable[[], BudgetUsage] | None = None,
        unassigned_docs: bool = False,
    ) -> None:
        self._store = store
        # 7c v2.1 stance_doc_coverage: a new document naming no profiled actor goes to one
        # stance researcher, picked by its doc id (stable across resumes)
        self._unassigned_docs = unassigned_docs
        self._data = data
        self._run_id = run_id
        self._rules = rules
        self._budget = budget
        self._routed: set[str] = set()
        self._handled_docs: dict[str, str] = {}  # doc_id -> event id that handled it
        self._chains: dict[str, _Chain] = {}  # contract_id -> open move chain
        for rec in store.logs.routes(run_id=run_id):
            event = store.objects.get(rec.event_id)
            if not isinstance(event, Event):
                raise LookupError(
                    f"route of {rec.event_id} is logged but the event is not in the store"
                )
            self._remember(event, rec.status)

    # ------------------------------------------------------------------ decide

    def route(self, event: Event) -> RoutedEvent:
        """Decide ``event``, log the decision, and return it."""
        out = self._decide(event)
        self._store.logs.log_route(out.record(self._run_id))
        self._remember(event, out.status)
        return out

    def _decide(self, event: Event) -> RoutedEvent:
        if event.id in self._routed:
            return RoutedEvent(event, "dropped", reason=f"{event.id} already routed")
        if event.kind == "new_source":
            doc_id = event.payload["doc_id"]
            if doc_id in self._handled_docs:
                first = self._handled_docs[doc_id]
                return RoutedEvent(
                    event, "dropped", reason=f"document {doc_id} already handled by {first}"
                )
        if event.kind == "market_move":
            chain = self._chains.get(event.payload["contract_id"])
            if chain is not None and self._continues(chain, event):
                return RoutedEvent(
                    event,
                    "merged",
                    merged_into=chain.handled_id,
                    reason=(
                        f"continues {chain.handled_id}: overlapping window, same direction, "
                        f"p_after within {self._rules.min_move_pts:g} pts of the handled move"
                    ),
                )
        tags, context = self._classify(event)
        return RoutedEvent(event, "handled", tags=tags, context=context)

    def _continues(self, chain: _Chain, event: Event) -> bool:
        p = event.payload
        overlaps = _parse(p["window_start"]) < chain.window_end
        same_way = _sign(p["delta_pts"]) == chain.sign
        thr = self._rules.min_move_pts / 100.0
        small = abs(p["p_after"] - chain.p_after) + _EPS < thr
        return overlaps and same_way and small

    def _remember(self, event: Event, status: RouteStatus) -> None:
        """Update the router's memory. Used live and when rebuilding from the store."""
        self._routed.add(event.id)
        if status == "dropped":
            return
        if event.kind == "new_source" and status == "handled":
            self._handled_docs.setdefault(event.payload["doc_id"], event.id)
        if event.kind == "market_move":
            p = event.payload
            end = _parse(p["window_end"])
            cid = p["contract_id"]
            if status == "handled":
                self._chains[cid] = _Chain(event.id, _sign(p["delta_pts"]), p["p_after"], end)
            else:
                chain = self._chains[cid]
                chain.window_end = max(chain.window_end, end)

    # ------------------------------------------------------------------ classify + context

    def _classify(self, event: Event) -> tuple[tuple[str, ...], dict[str, Any]]:
        t = event.created_at
        view = self._store.objects.as_of(t)
        targets = sorted(x.id for x in view.query(ImpactTarget))
        estimates = view.query(ImpactEstimate)
        extra: dict[str, Any] = {}
        actors: list[str] = []
        tags: list[str]

        if event.kind in ("market_move", "resolution"):
            related, fallback = dependent_targets(view, event.payload["contract_id"])
            extra["targets_fallback"] = fallback
            tags = [f"aggregator:{x}" for x in related]
        elif event.kind == "new_source":
            known = {a.id for a in view.query(ActorProfile)}
            mentioned = sorted(set(event.payload["actor_ids"]))
            actors = sorted({actor_profile_id(a) for a in mentioned} & known)
            extra["ignored_actors"] = [a for a in mentioned if actor_profile_id(a) not in known]
            related = _targets_citing(view, estimates, set(actors) | set(mentioned))
            if not actors and self._unassigned_docs and known:
                actors = [coverage_researcher(event.payload["doc_id"], sorted(known))]
                extra["coverage_assignment"] = actors[0]
            tags = [f"stance_researcher:{a}" for a in actors]
        elif event.kind == "heartbeat":
            cells = pending_cells(view, self._store, self._run_id, t)
            todo = [c for c in cells if not c.exhausted]
            extra["pending_cells"] = [c.summary() for c in todo]
            extra["pending_exhausted"] = [c.summary() for c in cells if c.exhausted]
            refreshable = [e for e in estimates if not is_placeholder(e)]
            oldest = min(refreshable, key=refresh_order, default=None)
            related = sorted({c.target_id for c in todo})
            tags = [f"pending_cell:{c.key}" for c in todo]
            extra["oldest_estimate"] = None
            if oldest is not None:
                related = sorted({*related, oldest.target_id})
                tags.append(f"impact_analyst:{oldest.id}")
                extra["oldest_estimate"] = {
                    "id": oldest.id,
                    "version": oldest.version,
                    "outcome_id": oldest.outcome_id,
                    "target_id": oldest.target_id,
                    "created_at": iso(oldest.created_at),
                }
        else:  # user_edit
            related, tags = targets, ["planner"]

        context: dict[str, Any] = {
            "as_of": iso(t),
            **self._market_context(view, t),
            "actors": actors,
            "targets": related,
            **extra,
            "forecasts": {x: _latest_forecast(view, x) for x in related},
            "budget": self._budget_context(),
        }
        return tuple(sorted(tags)), context

    def _market_context(self, view: StoreView, t: datetime) -> dict[str, Any]:
        drivers = sorted(view.query(DriverMarket), key=lambda m: m.contract_id)
        now = driver_probabilities(self._data, drivers, t)
        back = driver_probabilities(self._data, drivers, t - self._rules.window)
        day = driver_probabilities(self._data, drivers, t - RECENT_DAY)

        def pts(then: float | None, p: float | None) -> float | None:
            return None if then is None or p is None else round((p - then) * 100.0, 4)

        probs = {m.contract_id: now[m.contract_id].p for m in drivers}
        return {
            "probabilities": {c: None if p is None else round(p, 6) for c, p in probs.items()},
            "delta_pts": {
                c: {"window": pts(back[c].p, p), "day": pts(day[c].p, p)} for c, p in probs.items()
            },
        }

    def _budget_context(self) -> dict[str, Any] | None:
        if self._budget is None:
            return None
        u = self._budget()
        return {
            "llm_calls": u.llm_calls,
            "calls_remaining": u.calls_remaining,
            "tokens_remaining": u.tokens_remaining,
            "exhausted": u.reason,
        }


def dependent_targets(view: StoreView, contract_id: str) -> tuple[list[str], bool]:
    """A scoped driver's targets (7c v3). Otherwise: targets with a current estimate on an
    outcome involving the driver; all targets (and ``True``) when there are none. Used by the
    router and the market attributor (4b)."""
    for m in view.query(DriverMarket, contract_id=contract_id):
        if m.target_scope is not None:  # 7c v3: a scoped driver concerns its targets only
            return sorted(m.target_scope), False
    outs = {o.id for o in view.query(Outcome) if contract_id in o.components}
    related = sorted({e.target_id for e in view.query(ImpactEstimate) if e.outcome_id in outs})
    if related:
        return related, False
    return sorted(t.id for t in view.query(ImpactTarget)), True


def estimates_citing(view: StoreView, about: set[str]) -> list[ImpactEstimate]:
    """Current estimates that cite a claim about any of ``about`` (actor profile or entity ids).

    The code-only link from an actor to the estimates that rest on it (router context, and the
    rule orchestrator's "analysts whose actors changed").
    """
    claims = {c.id for c in view.query(Claim) if about & set(c.about)}
    return [e for e in view.query(ImpactEstimate) if claims & set(e.claim_ids)]


def _targets_citing(view: StoreView, estimates: list[ImpactEstimate], about: set[str]) -> list[str]:
    """Targets of current estimates that cite a claim about any of ``about``."""
    claims = {c.id for c in view.query(Claim) if about & set(c.about)}
    return sorted({e.target_id for e in estimates if claims & set(e.claim_ids)})


def _latest_forecast(view: StoreView, target: str) -> dict[str, Any] | None:
    found = view.query(Forecast, target_id=target)
    if not found:
        return None
    f = found[-1]
    return {"id": f.id, "version": f.version, "status": f.status, "mean": f.mean}
