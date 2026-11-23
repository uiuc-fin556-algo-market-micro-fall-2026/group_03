"""Changelog, agent activity, budget and escalations at ``as_of`` (phase-5.md §5a).

Log rows carry replay-clock times, so a row is visible at ``as_of`` when its ``created_at`` is at
or before it. Calls are summarised (role, agent, tool, tokens, latency, ok/error); directives show
their ``reason``, the orchestrator's own words. Compare mode is two ordinary reads plus the
changelog between them (``from`` exclusive, ``to`` inclusive): no new math.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from harness.api.evidence import directive_out, llm_call_out, tool_call_out
from harness.api.models import (
    ActivityOut,
    BudgetOut,
    ChangelogEntry,
    ChangelogOut,
    ChangeOut,
    DayBudget,
    EscalationGate,
    EscalationList,
    EscalationOut,
    EscalationVerdict,
    EventActivity,
    ForecastNumbers,
    OpeningPassOut,
    OperatorActionOut,
    ReviewOut,
    RouteOut,
    StepActivity,
)
from harness.api.queries import meta, scenario_at
from harness.api.runs import ApiError, ReadAt, RunRegistry, parse_as_of
from harness.core.models import Event, Verification
from harness.runtime.operator import operator_events
from harness.store import (
    ChangelogRecord,
    EscalationRecord,
    LLMCallRecord,
    StoreView,
    TargetChange,
)
from harness.verify.human import HUMAN_GATE, escalation_state


def _numbers(d: dict[str, Any] | None) -> ForecastNumbers | None:
    if d is None:
        return None
    estimated = d.get("status") == "estimated"
    return ForecastNumbers(
        version=int(d["version"]),
        status=str(d["status"]),
        method=d.get("method"),
        # numbers only for an estimated version: a null is never shown as a number
        mean=d.get("mean") if estimated else None,
        ci_low=d.get("ci_low") if estimated else None,
        ci_high=d.get("ci_high") if estimated else None,
        ci_level=d.get("ci_level") if estimated else None,
    )


def _change(c: TargetChange) -> ChangeOut:
    new = _numbers(c.new)
    assert new is not None
    return ChangeOut(
        target_id=c.target_id,
        forecast_id=c.forecast_id,
        from_version=c.from_version,
        to_version=c.to_version,
        kind=c.kind,
        reasons=list(c.reasons),
        old=_numbers(c.old),
        new=new,
    )


def changelog_entry(rec: ChangelogRecord) -> ChangelogEntry:
    return ChangelogEntry(
        id=rec.id,
        event_id=rec.event_id,
        created_at=rec.created_at,
        trigger=dict(rec.trigger),
        material=rec.material,
        changes=[_change(c) for c in rec.changes],
        unchanged=list(rec.unchanged),
        what_changed=rec.what_changed,
        why=rec.why,
        written_by=rec.written_by,
        links={k: list(v) for k, v in rec.links.items()},
    )


def changelog(r: ReadAt, *, from_: str | None, to: str | None, include_minor: bool) -> ChangelogOut:
    start, end = parse_as_of(from_), parse_as_of(to)
    upper = r.as_of if end is None or end > r.as_of else end
    if start is not None and start > upper:
        raise ApiError(422, "from must not be after to (or as_of)")
    entries = [
        changelog_entry(rec)
        for rec in r.store.logs.changelog(run_id=r.info.run_id)
        if rec.created_at <= upper
        and (start is None or rec.created_at > start)
        and (include_minor or rec.material)
    ]
    view = r.store.objects.as_of(upper)
    ops = [
        operator_action_out(e)
        for e in operator_events(view)
        if start is None or e.created_at > start
    ]
    return ChangelogOut(
        meta=meta(r),
        window_from=start,
        window_to=upper,
        include_minor=include_minor,
        entries=entries,
        operator_actions=ops,
    )


def operator_action_out(e: Event) -> OperatorActionOut:
    op = dict(e.payload["operator"])
    keep = {k: v for k, v in op.items() if k not in ("seq", "by", "action", "reason")}
    return OperatorActionOut(
        event_id=e.id,
        created_at=e.created_at,
        action=str(op.get("action")),
        description=str(e.payload.get("description", "")),
        reason=str(op.get("reason", "")),
        by=str(op.get("by", "user")),
        seq=int(op.get("seq", 0)),
        details=keep,
    )


# ------------------------------------------------------------------ activity


def review_out(v: Verification) -> ReviewOut:
    return ReviewOut(
        verification_id=v.id,
        version=v.version,
        subject_id=v.subject_id,
        subject_version=v.subject_version,
        target_id=v.target_id,
        outcome=v.outcome,
        reasons=list(v.reasons),
        gates={g.gate: g.status for g in v.gates},
        llm_calls=v.llm_calls,
    )


def _opening(calls: list[LLMCallRecord]) -> OpeningPassOut | None:
    """Phase 5g: the opening research pass among one step's calls (those with no event)."""
    mine = [c for c in calls if c.event_id is None]
    if not mine:
        return None
    return OpeningPassOut(
        llm_calls=len(mine),
        failed_llm_calls=sum(1 for c in mine if not c.ok),
        tokens_in=sum(c.tokens_in or 0 for c in mine),
        tokens_out=sum(c.tokens_out or 0 for c in mine),
        roles=dict(Counter(c.role for c in mine)),
    )


def _budget(
    r: ReadAt,
    llm_tokens: list[tuple[datetime, int, int]],
    opening: list[LLMCallRecord] | None = None,
) -> BudgetOut:
    b = scenario_at(r).budget
    days = [d for d in r.store.logs.replay_days(run_id=r.info.run_id) if d.clock_time <= r.as_of]
    today = r.as_of.date()
    used = [(t, i + o) for t, i, o in llm_tokens if t <= r.as_of]
    first = [c for c in opening or [] if c.created_at <= r.as_of]
    return BudgetOut(
        per_event_tokens=b.per_event,
        per_day_tokens=b.per_day,
        max_llm_calls_per_event=b.max_llm_calls_per_event,
        max_llm_calls_per_day=b.max_llm_calls_per_day,
        max_llm_calls_per_run=b.max_llm_calls_per_run,
        max_tokens_per_run=b.max_tokens_per_run,
        used_llm_calls=len(used),
        used_tokens=sum(n for _, n in used),
        days=[
            DayBudget(
                day=d.day,
                clock_time=d.clock_time,
                events_seen=d.events_seen,
                events_handled=d.events_handled,
                llm_calls=d.llm_calls,
                tokens=d.tokens,
                degraded_at=d.degraded_at,
            )
            for d in days
        ],
        today=today.isoformat(),
        today_llm_calls=sum(1 for t, _ in used if t.date() == today),
        today_tokens=sum(n for t, n in used if t.date() == today),
        opening_pass_llm_calls=len(first),
        opening_pass_tokens=sum((c.tokens_in or 0) + (c.tokens_out or 0) for c in first),
    )


def activity(r: ReadAt, *, from_: str | None = None, limit: int | None = None) -> ActivityOut:
    """Per replay-clock step: events (routing, directives, reviews) and the calls at that time.

    ASSUMPTION: calls are grouped by time, not by event: every call made while handling an event
    runs at that event's time, but two events at one step share it, so a call is shown under its
    step (docs/decisions.md "API: activity").
    """
    start = parse_as_of(from_)
    run_id = r.info.run_id
    view = r.store.objects.as_of(r.as_of)

    def visible(t: datetime) -> bool:
        return t <= r.as_of and (start is None or t > start)

    tools = [t for t in r.store.logs.tool_calls(run_id=run_id) if visible(t.created_at)]
    all_llm = r.store.logs.llm_calls(run_id=run_id)
    llms = [c for c in all_llm if visible(c.created_at)]
    routes = [x for x in r.store.logs.routes(run_id=run_id) if visible(x.created_at)]
    directives = [d for d in r.store.logs.directives(run_id=run_id) if visible(d.created_at)]
    reviews = [
        v
        for latest in view.query(Verification)
        for v in view.history(latest.id)
        if isinstance(v, Verification) and visible(v.created_at)
    ]
    # phase 5e: an operator's budget change or redirect is recorded, not routed: list it too
    ops = [e.id for e in operator_events(view) if visible(e.created_at)]
    event_ids = list(
        dict.fromkeys([x.event_id for x in routes] + [d.event_id for d in directives] + ops)
    )
    events = {e.id: e for e in (view.get(i) for i in event_ids) if isinstance(e, Event)}
    times = sorted(
        {e.created_at for e in events.values()}
        | {t.created_at for t in tools}
        | {c.created_at for c in llms}
    )
    if limit is not None:
        times = times[-limit:]  # the latest steps
    steps = []
    for at in times:
        evs = [
            EventActivity(
                event=e,
                routes=[
                    RouteOut(
                        status=x.status,
                        tags=list(x.tags),
                        merged_into=x.merged_into,
                        reason=x.reason,
                    )
                    for x in routes
                    if x.event_id == e.id
                ],
                directives=[directive_out(d) for d in directives if d.event_id == e.id],
                reviews=[review_out(v) for v in reviews if v.event_id == e.id],
            )
            for e in events.values()
            if e.created_at == at
        ]
        calls = [c for c in llms if c.created_at == at]
        steps.append(
            StepActivity(
                at=at,
                opening_pass=_opening(calls),
                events=evs,
                tool_calls=[tool_call_out(t) for t in tools if t.created_at == at],
                llm_calls=[llm_call_out(c) for c in calls],
                tokens_in=sum(c.tokens_in or 0 for c in calls),
                tokens_out=sum(c.tokens_out or 0 for c in calls),
            )
        )
    tokens = [(c.created_at, c.tokens_in or 0, c.tokens_out or 0) for c in all_llm]
    opening = [c for c in all_llm if c.event_id is None]
    return ActivityOut(meta=meta(r), budget=_budget(r, tokens, opening), steps=steps)


# ------------------------------------------------------------------ escalations


def escalations(
    registry: RunRegistry,
    *,
    as_of: str | None,
    scenario: str | None = None,
    run: str | None = None,
) -> EscalationList:
    """The human review queue of every run (or one scenario / run), as of ``as_of``."""
    wanted = parse_as_of(as_of)
    out: list[EscalationOut] = []
    for info in registry.newest_first():
        if (scenario and info.scenario_id != scenario) or (run and info.run_id != run):
            continue
        clock = registry.clock(info)
        cutoff = clock if wanted is None or wanted > clock else wanted
        store = registry.store(info)
        view = store.objects.as_of(cutoff)
        for e in store.logs.escalations(run_id=info.run_id):
            if e.created_at <= cutoff:
                out.append(_escalation_out(e, info.scenario_id, view))
    return EscalationList(as_of=wanted, escalations=out)


def _escalation_out(e: EscalationRecord, scenario_id: str, view: StoreView) -> EscalationOut:
    st = escalation_state(view, e)
    base: dict[str, Any] = dict(
        id=e.id,
        run_id=e.run_id,
        scenario_id=scenario_id,
        event_id=e.event_id,
        reason=e.reason,
        links=list(e.links),
        status=st.status if st is not None else e.status,
        created_at=e.created_at,
    )
    if st is None:
        return EscalationOut(**base)
    extra: dict[str, Any] = dict(
        subject_id=st.subject_id,
        subject_version=st.subject_version,
        gates=[
            EscalationGate(gate=g.gate, kind=g.kind, status=g.status, reasons=list(g.reasons))
            for g in st.failed_gates
        ],
        accept_refused=st.code_failures,
    )
    if st.review is not None:
        extra |= dict(
            target_id=st.review.target_id,
            outcome_id=st.review.outcome_id,
            proposed_by=st.review.proposed_by,
        )
    if st.verdict is not None:
        g = st.verdict.gate(HUMAN_GATE)
        d = g.details if g is not None else {}
        extra["verdict"] = EscalationVerdict(
            decision="accept" if st.verdict.outcome == "accepted" else "reject",
            reason=g.reasons[0] if g is not None and g.reasons else "",
            by=str(d.get("by", "user")),
            at=st.verdict.created_at,
            event_id=st.verdict.event_id,
        )
    return EscalationOut(**base, **extra)
