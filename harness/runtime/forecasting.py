"""Forecast versioning and the changelog (phase-3.md §3d). Plain code; the reporter only writes
the "why" of a material change caused by research.

**Material change** (:func:`material_change`), comparing a target's previous forecast version
with the new one:

- the mean moved by more than ``material_mean_change`` times the **old** forecast's sd, the sd
  recovered from its interval: ``sd = (ci_high - ci_low) / (2 z)``, ``z`` from ``ci_level``
  (with a zero-width old interval, any move counts);
- the status changed (estimated / no detectable effect / pending);
- both estimated, and the interval started or stopped containing zero.

The first version of a target is ``initial``, not material.

**Re-weighting** (:class:`Forecaster`) is code, not LLM: the aggregator recomputes the affected
targets with the driver probabilities and the store as they were at the event's time. A driver
whose venue of record has published its result counts as certain (p = 1 or 0). A new
``Forecast`` version is written only when its status, numbers, probabilities or input estimates
differ from the latest one. Affected targets: the router's ``aggregator:`` tags, the targets of
estimates written during the event, and every target on a heartbeat.
**Changelog** (:class:`Changelog`): after an event that wrote forecast versions, one entry
``chg_<event id>``, stored and appended to ``runs/<run_id>/changelog.md``. Code writes what
changed. The "why" is written by the reporter only for a material change caused by research
(an estimate written during the event is an input of a materially changed forecast); a material
change caused by probabilities alone, a minor change and an initial version get a code-written
"why" and no LLM call (docs/decisions.md: a deviation from the spec's wording, approved).
See docs/decisions.md "Forecast versioning and changelog".
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from statistics import NormalDist
from typing import Any, Literal

from harness.agents.changelog import run_changelog_reporter
from harness.agents.probabilities import bayes_inputs, driver_probabilities
from harness.core.budget import BudgetMeter
from harness.core.clock import ReplayClock
from harness.core.models import (
    Claim,
    DriverMarket,
    Event,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
    TriggerRules,
)
from harness.core.scenario_config import AnalysisSettings, VerifySettings
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import DataSource
from harness.llm.client import LLMClient
from harness.quant.aggregate import DEFAULT_CI_LEVEL, AggregateResult, Cell, Driver, Held, aggregate
from harness.runtime.orchestrator import EventResult, OrchestratedHandler
from harness.runtime.router import RoutedEvent
from harness.runtime.sources import iso
from harness.store import ChangelogRecord, RunStore, StoreView, TargetChange
from harness.tools.context import ToolContext
from harness.verify.accepted import accepted_evidence, hold_flagged, verified_inputs
from harness.verify.panel import VerifierPanel

_CONTENT = (
    "status",
    "mean",
    "ci_low",
    "ci_high",
    "ci_level",
    "input_estimate_ids",
    "probabilities_used",
    # aggregation: bayesian (phase 4c); defaults for simple forecasts
    "method",
    "units",
    "sd",
    "intervals",
    "mc_draws",
    "mc_seed",
    "joint_model",
    "market_evidence_refs",
    "probability_band_sd",
    "held_estimates",  # phase 4d
    "no_detectable_label",  # 7c v2.1
)

# Carried into a new version but not compared: the shape follows from the same draws as the
# numbers, so it never decides on its own whether a version is written (docs/decisions.md
# "Forecast shape"). Shape on or off, the same versions are written.
_CARRIED = (*_CONTENT, "shape")

_EPS = 1e-12


@dataclass(frozen=True)
class Materiality:
    kind: Literal["initial", "material", "minor"]
    reasons: list[str] = field(default_factory=list)

    @property
    def material(self) -> bool:
        return self.kind == "material"


def forecast_sd(f: Forecast) -> float | None:
    """The stored Monte Carlo sd, else the sd implied by a normal interval, or None."""
    if f.status != "estimated":
        return None
    if f.sd is not None:
        return f.sd
    if f.ci_low is None or f.ci_high is None or f.ci_level is None:
        return None
    z = NormalDist().inv_cdf(0.5 + f.ci_level / 2)
    return (f.ci_high - f.ci_low) / (2 * z)


def _contains_zero(f: Forecast) -> bool:
    assert f.ci_low is not None and f.ci_high is not None
    return f.ci_low <= 0.0 <= f.ci_high


def material_change(old: Forecast | None, new: Forecast, threshold: float) -> Materiality:
    if old is None:
        return Materiality("initial", ["first forecast version"])
    reasons: list[str] = []
    if old.status != new.status:
        reasons.append(f"status {old.status} -> {new.status}")
    elif new.status == "estimated":
        assert old.mean is not None and new.mean is not None
        sd = forecast_sd(old)
        delta = new.mean - old.mean
        if sd is not None and sd > _EPS:
            moved = delta / sd
            if abs(moved) > threshold:
                reasons.append(f"mean moved {moved:.2f} sd (threshold {threshold:g})")
        elif abs(delta) > _EPS:
            reasons.append("mean moved with a zero-width interval before")
        was, now = _contains_zero(old), _contains_zero(new)
        if was and not now:
            reasons.append("interval now excludes zero")
        elif now and not was:
            reasons.append("interval now contains zero")
    return Materiality("material" if reasons else "minor", reasons)


# ================================================================== re-weighting


@dataclass(frozen=True)
class ForecastUpdate:
    target_id: str
    old: Forecast | None
    new: Forecast
    materiality: Materiality


@dataclass(frozen=True)
class ReweightResult:
    at: datetime
    updates: list[ForecastUpdate]
    unchanged: list[str]  # affected targets whose forecast did not change
    probabilities: dict[str, float | None]  # contract id -> p used
    cells: dict[tuple[str, str], Cell]


def _drivers(view: StoreView) -> tuple[list[DriverMarket], list[Driver]]:
    markets = sorted(view.query(DriverMarket), key=lambda m: m.contract_id)
    outcomes = view.query(Outcome)
    drivers = []
    for m in markets:
        single = {
            o.components[m.contract_id]: o.id
            for o in outcomes
            if list(o.components) == [m.contract_id]
        }
        yes = single.get(True, f"out_{m.contract_id}_yes")
        no = single.get(False, f"out_{m.contract_id}_no")
        scope = None if m.target_scope is None else frozenset(m.target_scope)
        drivers.append(Driver(m.contract_id, yes, no, scope))
    return markets, drivers


class Forecaster:
    def __init__(
        self,
        store: RunStore,
        data: DataSource,
        *,
        scenario_id: str,
        rules: TriggerRules,
        ci_level: float = DEFAULT_CI_LEVEL,
        analysis: AnalysisSettings | None = None,
        verify: VerifySettings | None = None,
    ) -> None:
        self._store = store
        self._data = data
        self._scenario_id = scenario_id
        self._rules = rules
        self._ci_level = ci_level
        self._analysis = analysis or AnalysisSettings()
        self._verify = verify or VerifySettings()

    def affected(self, routed: RoutedEvent, written: Iterable[str]) -> list[str]:
        """Target ids to re-aggregate after ``routed``, given the ids written while handling it."""
        view = self._store.objects.as_of(routed.event.created_at)
        out = {t.split(":", 1)[1] for t in routed.tags if t.startswith("aggregator:")}
        if routed.event.kind == "heartbeat":
            out |= {t.id for t in view.query(ImpactTarget)}
        if routed.event.kind == "user_edit":  # phase 5e: the targets an operator flag touches
            out |= {str(t) for t in routed.event.payload.get("targets", [])}
        for oid in written:
            if oid.startswith(("est_", "mev_")):
                obj = view.get(oid)
                if isinstance(obj, ImpactEstimate | MarketEvidence):
                    out.add(obj.target_id)
        return sorted(out)

    def probabilities(
        self, markets: Sequence[DriverMarket], at: datetime
    ) -> dict[str, float | None]:
        probs = {k: v.p for k, v in driver_probabilities(self._data, markets, at).items()}
        record = {(m.contract_id, m.venue) for m in markets}
        for c in self._data.markets.list_contracts(as_of=at):
            if (c.contract_id, c.venue) not in record or c.resolved_at is None:
                continue
            if c.resolved_at <= at and c.resolution is not None:
                probs[c.contract_id] = 1.0 if c.resolution == "yes" else 0.0
        return probs

    def compute(
        self,
        target_ids: Sequence[str],
        at: datetime,
        *,
        fixed: Mapping[str, bool] | None = None,
        odds_at: datetime | None = None,
    ) -> AggregateResult:
        """The forecasts and cells ``update`` would compute at ``at``, without storing anything
        (the phase 4e scorer reads a finished run's cells this way).

        ``fixed`` (contract id -> outcome, session 5d "what if") sets those drivers' probability to
        1 or 0 before the bands and the joint model are built, exactly as a resolved driver is
        treated; every other driver keeps its market odds. ASSUMPTION (docs/decisions.md "What-if
        picks"): the other drivers are not conditioned on the fixed ones through the copula.
        Callers validate the contract ids; an unknown id is a ``KeyError`` here.

        ``odds_at`` (7c v2.2 evaluation) takes the market odds, bands and copula from that time
        while the evidence stays as stored at ``at``: the counterfactual that splits a forecast's
        change into research and odds. None (the default) means ``at``.
        """
        odds = None if odds_at is None else ensure_utc(odds_at)
        return self._compute(target_ids, ensure_utc(at), fixed or {}, odds)[0]

    def _compute(
        self,
        target_ids: Sequence[str],
        at: datetime,
        fixed: Mapping[str, bool] | None = None,
        odds_at: datetime | None = None,
    ) -> tuple[AggregateResult, dict[str, float | None]]:
        view = self._store.objects.as_of(at)
        odds = at if odds_at is None else odds_at
        wanted = set(target_ids)
        targets = [t for t in view.query(ImpactTarget) if t.id in wanted]
        markets, drivers = _drivers(view)
        market = self.probabilities(markets, odds)
        probs = dict(market)
        for cid, outcome in (fixed or {}).items():
            if cid not in probs:
                raise KeyError(f"no driver {cid!r}")
            probs[cid] = 1.0 if outcome else 0.0
        estimates = view.query(ImpactEstimate)
        held: list[Held] = []
        if self._verify.enabled:  # phase 4d: only verified versions reach the forecast
            estimates, held = verified_inputs(view, estimates)
        estimates, held = hold_flagged(view, estimates, held)  # phase 5e: operator flags
        bayes = None
        if self._analysis.aggregation == "bayesian":
            # the bands from the market odds: a fixed driver keeps its band's random numbers
            bayes, _ = bayes_inputs(self._data, view, markets, odds, market, self._analysis)
            bayes = replace(bayes, fixed=frozenset(fixed or ()))
            if self._verify.enabled:
                bayes = replace(
                    bayes, market_evidence=accepted_evidence(view, bayes.market_evidence)
                )
        agg = aggregate(
            scenario_id=self._scenario_id,
            as_of=at,
            targets=targets,
            drivers=drivers,
            probabilities=probs,
            estimates=estimates,
            claims={c.id: c for c in view.query(Claim)},
            ci_level=self._ci_level,
            aggregation=self._analysis.aggregation,
            bayes=bayes,
            held=held,
        )
        return agg, probs

    def update(self, target_ids: Sequence[str], at: datetime) -> ReweightResult:
        """Re-aggregate ``target_ids`` at ``at`` and store the forecasts that changed."""
        at = ensure_utc(at)
        agg, probs = self._compute(target_ids, at)
        view = self._store.objects.as_of(at)
        updates: list[ForecastUpdate] = []
        unchanged: list[str] = []
        for fresh in sorted(agg.forecasts, key=lambda f: f.target_id):
            old = view.get(fresh.id)
            if old is not None and not isinstance(old, Forecast):
                raise TypeError(f"{fresh.id} is not a Forecast")
            if old is None:
                new = fresh
            elif all(getattr(old, k) == getattr(fresh, k) for k in _CONTENT):
                unchanged.append(fresh.target_id)
                continue
            else:
                new = old.next_version(
                    created_at=at, as_of=at, **{k: getattr(fresh, k) for k in _CARRIED}
                )
            self._store.objects.put(new)
            m = material_change(old, new, self._rules.material_mean_change)
            updates.append(ForecastUpdate(fresh.target_id, old, new, m))
        return ReweightResult(at, updates, unchanged, probs, agg.cells)


# ================================================================== changelog


def _numbers(f: Forecast) -> dict[str, Any]:
    return {
        "version": f.version,
        "method": f.method,
        "status": f.status,
        "mean": f.mean,
        "ci_low": f.ci_low,
        "ci_high": f.ci_high,
        "ci_level": f.ci_level,
    }


def _fmt(f: Forecast) -> str:
    if f.status == "estimated":
        assert f.mean is not None and f.ci_low is not None and f.ci_high is not None
        level = round((f.ci_level or 0) * 100)
        return f"mean {f.mean:.4f} [{f.ci_low:.4f}, {f.ci_high:.4f}] at {level}%"
    return "no detectable effect" if f.status == "no_detectable_effect" else "pending"


def _line(u: ForecastUpdate) -> str:
    if u.old is None:
        return f"{u.target_id}: v{u.new.version} (initial): {_fmt(u.new)}"
    why = f": {'; '.join(u.materiality.reasons)}" if u.materiality.reasons else ""
    return (
        f"{u.target_id}: v{u.old.version} -> v{u.new.version}: "
        f"{_fmt(u.old)} -> {_fmt(u.new)} ({u.materiality.kind}{why})"
    )


def trigger_summary(routed: RoutedEvent) -> dict[str, Any]:
    return {"kind": routed.event.kind, "summary": event_summary(routed.event)}


# Events whose effect reaches a forecast through the probabilities (phase 5f trigger credit).
CREDITED_KINDS = ("market_move", "resolution")


def co_triggers(
    store: RunStore, run_id: str, event: Event, since: datetime | None
) -> list[dict[str, Any]]:
    """Probability events folded into this re-weighting without an entry of their own (phase 5f):

    - events the router **merged** (debounce), in ``(since, event time]``;
    - other events at **the same time** that have no changelog entry yet: the forecaster reads the
      probabilities at that time, so this entry already includes them (their own turn changes
      nothing and writes no entry).

    ``since`` is the time of the run's previous changelog entry. Oldest first, then by id.
    """
    at = event.created_at
    view = store.objects.as_of(at)
    statuses: dict[str, set[str]] = {}
    for r in store.logs.routes(run_id=run_id):
        statuses.setdefault(r.event_id, set()).add(r.status)
    entered = {c.event_id for c in store.logs.changelog(run_id=run_id)}
    found = []
    for e in view.query(Event):
        if e.id == event.id or e.kind not in CREDITED_KINDS or e.created_at > at:
            continue
        if since is not None and e.created_at <= since:
            continue
        merged = "merged" in statuses.get(e.id, set())
        same_time = e.created_at == at and e.id not in entered
        if merged or same_time:
            found.append(e)
    found.sort(key=lambda e: (e.created_at, e.id))
    return [{"event_id": e.id, "kind": e.kind, "summary": event_summary(e)} for e in found]


def event_summary(e: Event) -> str:
    p = e.payload
    if e.kind == "market_move":
        text = f"{p['contract_id']} {p['p_before']:.3f} -> {p['p_after']:.3f} on {p['venue']}"
    elif e.kind == "resolution":
        text = f"{p['contract_id']} resolved {p['value']} on {p['venue']}"
    elif e.kind == "new_source":
        text = f"new document {p['doc_id']}: {str(p.get('title', ''))[:120]}"
    elif e.kind == "heartbeat":
        text = f"scheduled sweep at {p.get('scheduled_at', iso(e.occurred_at))}"
    else:
        text = f"user edit: {str(p.get('description', ''))[:120]}"
    return text


class ChangelogReporter:
    """Runs the reporter role for one entry (agent ids ``reporter#<n>``, n per run)."""

    def __init__(
        self,
        *,
        store: RunStore,
        data: DataSource,
        llm: LLMClient,
        budget: BudgetMeter,
        run_id: str,
        scenario_id: str,
        scenario: str | Callable[[datetime], str],
        max_role_tokens: int | None = None,
    ) -> None:
        self._store = store
        self._data = data
        self._llm = llm
        self._budget = budget
        self._run_id = run_id
        self._scenario_id = scenario_id
        self._scenario = scenario
        self._max_role_tokens = max_role_tokens

    def write(
        self,
        at: datetime,
        trigger: dict[str, Any],
        what_changed: str,
        links: dict[str, list[str]],
    ) -> tuple[str | None, str, str | None]:
        """(why or None, agent id, note when there is no why)."""
        done = [
            e
            for e in self._store.logs.changelog(run_id=self._run_id)
            if e.written_by.startswith("reporter#")
        ]
        agent_id = f"reporter#{len(done) + 1}"
        ctx = ToolContext(
            as_of=at,
            run_id=self._run_id,
            scenario_id=self._scenario_id,
            agent_id=agent_id,
            data=self._data,
            store=self._store,
            budget=self._budget,
            clock=ReplayClock(start=at, end=at),
        )
        scenario = self._scenario(at) if callable(self._scenario) else self._scenario
        result, why = run_changelog_reporter(
            scenario=scenario,
            trigger=trigger,
            what_changed=what_changed,
            links=links,
            llm=self._llm,
            ctx=ctx,
            max_role_tokens=self._max_role_tokens,
        )
        if why is None:
            return None, agent_id, f"the reporter gave no accepted text (status {result.status})"
        return why, agent_id, None


class Changelog:
    def __init__(
        self,
        store: RunStore,
        *,
        run_id: str,
        scenario_id: str,
        path: Path | None,
        reporter: ChangelogReporter | None = None,
    ) -> None:
        self._store = store
        self._run_id = run_id
        self._scenario_id = scenario_id
        self._path = path
        self._reporter = reporter
        # Set by the replay runner when the day's LLM budget is used up: code writes the why.
        self.reporter_disabled: str | None = None

    def record(
        self, routed: RoutedEvent, result: EventResult, rw: ReweightResult
    ) -> ChangelogRecord:
        event = routed.event
        at = event.created_at
        view = self._store.objects.as_of(at)
        trigger = trigger_summary(routed)
        # phase 5f: every probability event this re-weighting folds in is named, not just the
        # first (stored entries are never rewritten; older ones keep their single trigger)
        entries_at = [c.created_at for c in self._store.logs.changelog(run_id=self._run_id)]
        since = max(entries_at) if entries_at else None
        also = co_triggers(self._store, self._run_id, event, since)
        if also:
            trigger = {
                **trigger,
                "summary": "; ".join([trigger["summary"], *(x["summary"] for x in also)]),
                "also": also,
            }
        written = set(result.written())
        material = [u for u in rw.updates if u.materiality.material]
        new_inputs = sorted(
            {e for u in rw.updates for e in u.new.input_estimate_ids if e in written}
        )
        claims: dict[str, None] = {}
        for eid in new_inputs:
            est = view.get(eid)
            if isinstance(est, ImpactEstimate):
                claims.update(dict.fromkeys(est.claim_ids))
        links = {
            "events": [event.id, *(x["event_id"] for x in also)],
            "directives": [f"{rnd}.{o.index}" for rnd, o in result.executed() if o.kind != "noop"],
            "estimates": new_inputs,
            "claims": list(claims),
            "forecasts": [u.new.id for u in rw.updates],
        }
        probs = ", ".join(
            f"{c} {p:.3f}" if p is not None else f"{c} none"
            for c, p in sorted(rw.probabilities.items())
        )
        what = "\n".join([*(_line(u) for u in rw.updates), f"probabilities used: {probs}"])
        research = bool(material) and any(set(u.new.input_estimate_ids) & written for u in material)
        written_by = "code"
        if material and research:
            note = self.reporter_disabled or "no reporter configured"
            why: str | None = None
            if self._reporter is not None and self.reporter_disabled is None:
                why, agent, note_or_none = self._reporter.write(at, trigger, what, links)
                if why is not None:
                    written_by = agent
                note = note_or_none or ""
            if why is None:
                cited = ", ".join(new_inputs) or "none"
                why = (
                    f"Code summary ({note}): new estimate(s) {cited} changed the forecast; "
                    f"claims: {', '.join(claims) or 'none'}."
                )
        elif material:
            moved = []
            for u in material:
                if u.old is not None:
                    for oid, p in sorted(u.new.probabilities_used.items()):
                        before = u.old.probabilities_used.get(oid)
                        if before is not None and before != p:
                            moved.append(f"{oid} {before:.3f} -> {p:.3f}")
            why = (
                "Probability-only change: the estimates did not change; the outcome "
                f"probabilities moved ({', '.join(dict.fromkeys(moved)) or 'see above'})."
            )
        elif all(u.old is None for u in rw.updates):
            why = "Initial forecast version(s): " + ", ".join(u.target_id for u in rw.updates) + "."
        else:
            why = (
                "Minor update: "
                + "; ".join(f"{u.target_id} v{u.new.version}" for u in rw.updates)
                + " (no material change)."
            )
        rec = ChangelogRecord(
            id=f"chg_{event.id}",
            run_id=self._run_id,
            scenario_id=self._scenario_id,
            event_id=event.id,
            trigger=trigger,
            changes=[
                TargetChange(
                    target_id=u.target_id,
                    forecast_id=u.new.id,
                    from_version=u.old.version if u.old is not None else None,
                    to_version=u.new.version,
                    kind=u.materiality.kind,
                    reasons=list(u.materiality.reasons),
                    old=_numbers(u.old) if u.old is not None else None,
                    new=_numbers(u.new),
                )
                for u in rw.updates
            ],
            unchanged=list(rw.unchanged),
            material=bool(material),
            what_changed=what,
            why=why,
            written_by=written_by,
            links=links,
            created_at=at,
        )
        self._store.logs.log_changelog(rec)
        if self._path is not None:
            self._append(rec)
        return rec

    def rewrite(self) -> None:
        """Rebuild the markdown file from the stored entries (a resumed replay restores the
        store to a checkpoint; the file may hold entries written after it)."""
        if self._path is None:
            return
        if self._path.exists():
            self._path.unlink()
        for rec in self._store.logs.changelog(run_id=self._run_id):
            self._append(rec)

    def _append(self, rec: ChangelogRecord) -> None:
        assert self._path is not None
        head = f"## {iso(rec.created_at)} — {rec.trigger['kind']} `{rec.event_id}`"
        head += " (material)" if rec.material else ""
        links = "; ".join(f"{k}: {', '.join(v)}" for k, v in rec.links.items() if v)
        body = [
            head,
            "",
            str(rec.trigger["summary"]),
            "",
            *(f"- {line}" for line in rec.what_changed.splitlines()),
            "",
            f"Why ({rec.written_by}): {rec.why}",
            "",
            f"Links: {links}",
            "",
        ]
        self._path.parent.mkdir(parents=True, exist_ok=True)
        prefix = "\n" if self._path.exists() and self._path.stat().st_size else ""
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(prefix + "\n".join(body))


# ================================================================== the bus handler


class ForecastingHandler:
    """The bus handler of the loop: orchestrate (3c), verify (4d), then re-weight and log the
    change (3d)."""

    def __init__(
        self,
        orchestrated: OrchestratedHandler,
        forecaster: Forecaster,
        changelog: Changelog,
        panel: VerifierPanel | None = None,
    ) -> None:
        self._orchestrated = orchestrated
        self._forecaster = forecaster
        self._changelog = changelog
        self._panel = panel  # phase 4d: verification between the research and the forecast

    async def __call__(self, routed: RoutedEvent) -> None:
        await asyncio.to_thread(self.handle, routed)

    def handle(self, routed: RoutedEvent) -> ChangelogRecord | None:
        result = self._orchestrated.handle(routed)
        reviewed: list[str] = []
        if self._panel is not None and self._panel.enabled:
            panel = self._panel.review(routed.event.created_at, routed.event)
            reviewed = [v.subject_id for v in panel.reviews]
        targets = self._forecaster.affected(routed, [*result.written(), *reviewed])
        if not targets:
            return None
        rw = self._forecaster.update(targets, routed.event.created_at)
        if not rw.updates:
            return None
        return self._changelog.record(routed, result, rw)
