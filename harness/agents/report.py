"""Report data and rendering (phase-2.md §2d). Code renders every number; the LLM writes prose.

:func:`build_report_data` reads the stored objects (and the probability quotes of this run) into
:class:`ReportData`, which is written as ``report.json``. :func:`render_markdown` turns it into
``report.md``. Every number in the probability, forecast and matrix tables carries a footnote:

- ``[^pN]`` a driver probability: the quote it came from (venue, time, bid, ask, last);
- ``[^fN]`` a forecast: the cells and probabilities behind it;
- ``[^cN]`` a matrix cell: estimate ids, claim ids, source URLs, quoted spans, price windows.

"No detectable effect" and "pending" are text, never 0. The reporter's prose (``summary`` and
``reading``) is placed into two sections; it may cite these footnotes and adds no numbers of its
own. See docs/decisions.md "Report: code renders numbers, the LLM writes prose".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from harness.agents.probabilities import DriverProbability
from harness.core.models import (
    Claim,
    DriverMarket,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    Outcome,
    Scenario,
)
from harness.quant.aggregate import Cell
from harness.store import StoreView

QUESTION_HEADING = "Question"
SUMMARY_HEADING = "Summary"
PROBABILITY_HEADING = "Driver probabilities used"
FORECAST_HEADING = "Forecast"
MATRIX_HEADING = "Conditional matrix"
DISCOVERY_HEADING = "Target discovery"
READING_HEADING = "Reading the evidence"
NOTES_HEADING = "Notes"
EVIDENCE_HEADING = "Evidence"
FOOTNOTES_HEADING = "Footnotes"

CHECKED_TABLES = (PROBABILITY_HEADING, FORECAST_HEADING, MATRIX_HEADING)
PROSE_SECTIONS = {"summary": SUMMARY_HEADING, "reading": READING_HEADING}
NO_PROSE = {
    "summary": "_The reporter wrote no summary._",
    "reading": "_The reporter wrote no reading of the evidence._",
}
STATUS_TEXT = {
    "no_detectable_effect": "no detectable effect",
    "pending": "pending",
    # phase 4d: a cell or forecast held back by the verifier panel, never shown as plain pending
    "awaiting_review": "awaiting review",
    "escalated": "escalated for human review",
    "in_review": "in review",
}
HELD_ORDER = ("escalated", "awaiting_review", "in_review")


def shown_status(status: str, held: Mapping[str, str]) -> str:
    """The status a reader sees: a pending result held back by the verifier says why."""
    if status != "pending" or not held:
        return status
    states = set(held.values())
    return next(s for s in HELD_ORDER if s in states)


class _M(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceRef(_M):
    claim_id: str
    source_url: str
    quoted_span: str


class PriceWindow(_M):
    ticker: str
    start: datetime
    end: datetime


class Footnote(_M):
    id: str
    kind: Literal["probability", "forecast", "cell"]
    text: str
    claim_ids: list[str] = Field(default_factory=list)
    estimate_ids: list[str] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    price_refs: list[PriceWindow] = Field(default_factory=list)


class ProbabilityRow(_M):
    contract_id: str
    title: str
    venue: str
    p: float | None
    method: str | None
    quote_ts: datetime | None
    footnote: str | None
    note: str | None = None


class ForecastRow(_M):
    forecast_id: str
    target_id: str
    ticker: str | None
    name: str | None
    status: str
    mean: float | None  # None unless estimated: a null is never 0
    ci_low: float | None
    ci_high: float | None
    ci_level: float | None
    footnote: str
    no_detectable_label: bool = False  # 7c v2.1: a market-prior number with no detected effect


class MatrixCell(_M):
    outcome_id: str
    outcome_label: str
    target_id: str
    status: str
    mean: float | None
    sd: float | None
    footnote: str
    note: str | None = None


class DiscoverySummary(_M):
    proposed: int
    kept: int
    dropped: list[tuple[str, str]]  # (ticker, reason)
    with_effect: int
    auto_accepted: bool = True


class EvidenceItem(_M):
    claim_id: str
    text: str
    source_url: str
    quoted_span: str
    published_at: datetime
    confidence: float
    created_by: str | None


class ReportData(_M):
    run_id: str
    scenario_id: str
    question: str
    as_of: datetime
    probabilities: list[ProbabilityRow]
    forecasts: list[ForecastRow]
    outcomes: list[tuple[str, str]]  # (outcome id, label), matrix row order
    targets: list[str]  # target ids, matrix column order
    matrix: list[MatrixCell]
    discovery: DiscoverySummary | None = None
    notes: list[str] = Field(default_factory=list)
    evidence: list[EvidenceItem]
    footnotes: list[Footnote]
    prose: dict[str, str] = Field(default_factory=dict)
    check: dict[str, Any] | None = None  # filled in after the report check
    run_info: dict[str, Any] = Field(default_factory=dict)  # budget, overrides, statuses


# ------------------------------------------------------------------ building


def _num(x: float) -> str:
    return f"{x:.3f}"


def _opt(x: float | None) -> str:
    return "n/a" if x is None else _num(x)


def _clip(text: str, n: int = 160) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def build_report_data(
    view: StoreView,
    *,
    run_id: str,
    scenario_id: str,
    as_of: datetime,
    probabilities: Mapping[str, DriverProbability],
    cells: Mapping[tuple[str, str], Cell],
    notes: Sequence[str] = (),
    discovery: DiscoverySummary | None = None,
    prose: Mapping[str, str] | None = None,
) -> ReportData:
    scenario = view.get(scenario_id)
    if not isinstance(scenario, Scenario):
        raise ValueError(f"scenario {scenario_id!r} is not in the store")
    markets: list[DriverMarket] = []
    for mid in scenario.driver_market_ids:
        market = view.get(mid)
        if isinstance(market, DriverMarket):
            markets.append(market)
    all_outcomes = view.query(Outcome)
    outcomes: list[Outcome] = []
    for m in markets:
        mine = [o for o in all_outcomes if list(o.components) == [m.contract_id]]
        outcomes += sorted(mine, key=lambda o: not o.components[m.contract_id])  # yes first
    target_ids = list(dict.fromkeys(t for _, t in cells))
    targets = {t: view.get(t) for t in target_ids}
    claims = {c.id: c for c in view.query(Claim)}
    footnotes: list[Footnote] = []

    # probabilities
    prob_rows: list[ProbabilityRow] = []
    prob_fn: dict[str, str] = {}
    for m in markets:
        dp = probabilities.get(m.contract_id)
        fid = None
        if dp is not None and dp.p is not None:
            fid = f"p{len(prob_fn) + 1}"
            prob_fn[m.contract_id] = fid
            parts = [f"{dp.method} of the latest {dp.venue} quote for {m.contract_id}"]
            if dp.quote_ts is not None:
                parts.append(f"at {dp.quote_ts.isoformat()}")
            sides = ", ".join(
                f"{k} {_num(v)}"
                for k, v in (("bid", dp.bid), ("ask", dp.ask), ("last", dp.last))
                if v is not None
            )
            text = (
                " ".join(parts)
                + (f" ({sides})" if sides else "")
                + "; venue of record (assumption)."
            )
            footnotes.append(Footnote(id=fid, kind="probability", text=text))
        prob_rows.append(
            ProbabilityRow(
                contract_id=m.contract_id,
                title=m.title,
                venue=m.venue,
                p=dp.p if dp else None,
                method=dp.method if dp else None,
                quote_ts=dp.quote_ts if dp else None,
                footnote=fid,
                note=dp.note if dp else "no probability",
            )
        )

    # cells (rows = outcomes, columns = targets)
    matrix: list[MatrixCell] = []
    cell_fn: dict[tuple[str, str], str] = {}
    for o in outcomes:
        for t in target_ids:
            cell = cells.get((o.id, t))
            if cell is None:
                continue
            fid = f"c{len(cell_fn) + 1}"
            cell_fn[(o.id, t)] = fid
            footnotes.append(_cell_footnote(fid, cell, view, claims))
            matrix.append(
                MatrixCell(
                    outcome_id=o.id,
                    outcome_label=o.label,
                    target_id=t,
                    status=shown_status(cell.status, cell.held),
                    mean=cell.mean if cell.status == "estimated" else None,
                    sd=cell.sd if cell.status == "estimated" else None,
                    footnote=fid,
                    note=cell.note,
                )
            )

    # forecasts
    forecast_rows: list[ForecastRow] = []
    for i, t in enumerate(target_ids, start=1):
        fct = view.get(f"fct_{t}")
        if not isinstance(fct, Forecast):
            continue
        target = targets.get(t)
        fid = f"f{i}"
        refs = " ".join(f"[^{cell_fn[k]}]" for k in cell_fn if k[1] == t)
        prefs = " ".join(f"[^{v}]" for v in prob_fn.values())
        if fct.status == "estimated" and fct.method != "simple":
            mev = ", ".join(fct.market_evidence_refs) or "none"
            led = (
                " Market-led: passed market evidence filled a cell research left without a "
                "number (wide neutral prior)."
                if fct.method == "bayesian_market_led"
                else ""
            )
            kind = "passed market evidence"
            if fct.method == "bayesian_market_prior":  # 7c v2.1
                kind = "market evidence (passed or not)"
                led = (
                    " Market prior: evidence that did not pass was combined with the wide "
                    "neutral prior where research gave no number."
                    + (
                        " No detectable effect: research and markets detected none; the "
                        "number is the market prior."
                        if fct.no_detectable_label
                        else ""
                    )
                )
            text = (
                f"{fct.id}: research prior combined with {kind} ({mev}) by "
                f"precision; {fct.mc_draws} Monte Carlo draws over each driver's probability "
                f"band and the joint outcome model ({fct.joint_model}); central "
                f"{fct.ci_level:.0%} interval.{led} Cells {refs}; probabilities {prefs}."
            )
        elif fct.status == "estimated":
            text = (
                f"{fct.id}: sum over drivers of p·mean(yes) + (1−p)·mean(no), variances added "
                f"(drivers assumed independent); normal {fct.ci_level:.0%} interval. "
                f"Cells {refs}; probabilities {prefs}."
            )
        elif fct.status == "no_detectable_effect":
            text = f"{fct.id}: every cell shows no detectable effect. Cells {refs}."
        elif fct.held_estimates:
            text = (
                f"{fct.id}: {STATUS_TEXT[shown_status(fct.status, fct.held_estimates)]}: the "
                "verifier panel holds back "
                + ", ".join(
                    f"{k} ({STATUS_TEXT[v]})" for k, v in sorted(fct.held_estimates.items())
                )
                + f". Cells {refs}."
            )
        else:
            text = f"{fct.id}: pending: at least one cell or probability is missing. Cells {refs}."
        footnotes.append(
            Footnote(id=fid, kind="forecast", text=text, estimate_ids=list(fct.input_estimate_ids))
        )
        forecast_rows.append(
            ForecastRow(
                forecast_id=fct.id,
                target_id=t,
                ticker=target.ticker if isinstance(target, ImpactTarget) else None,
                name=str(target.metadata.get("name"))
                if isinstance(target, ImpactTarget) and target.metadata.get("name")
                else None,
                status=shown_status(fct.status, fct.held_estimates),
                mean=fct.mean,
                ci_low=fct.ci_low,
                ci_high=fct.ci_high,
                ci_level=fct.ci_level,
                footnote=fid,
                no_detectable_label=fct.no_detectable_label,
            )
        )

    evidence = [
        EvidenceItem(
            claim_id=c.id,
            text=c.text,
            source_url=c.source_url,
            quoted_span=c.quoted_span,
            published_at=c.published_at,
            confidence=c.confidence,
            created_by=c.created_by,
        )
        for c in claims.values()
    ]
    order = {"p": 0, "f": 1, "c": 2}
    footnotes.sort(key=lambda f: (order[f.id[0]], int(f.id[1:])))
    return ReportData(
        run_id=run_id,
        scenario_id=scenario_id,
        question=scenario.question,
        as_of=as_of,
        probabilities=prob_rows,
        forecasts=forecast_rows,
        outcomes=[(o.id, o.label) for o in outcomes],
        targets=target_ids,
        matrix=matrix,
        discovery=discovery,
        notes=list(notes),
        evidence=evidence,
        footnotes=footnotes,
        prose=dict(prose or {}),
    )


def _cell_footnote(fid: str, cell: Cell, view: StoreView, claims: Mapping[str, Claim]) -> Footnote:
    head = f"Cell {cell.outcome_id} × {cell.target_id}"
    estimates = {
        eid: e for eid in cell.estimate_ids if isinstance(e := view.get(eid), ImpactEstimate)
    }
    parts: list[str] = []
    claim_ids: list[str] = []
    sources: list[SourceRef] = []
    prices: list[PriceWindow] = []
    if cell.status == "estimated":
        parts.append(f"{head}: weighted by evidence score.")
        for eid, w in cell.weights.items():
            e = estimates[eid]
            parts.append(
                f"{eid} (weight {w:.2f}, mean {_opt(e.mean)}, sd {_opt(e.sd)}, "
                f"{e.method}, by {e.created_by})"
                + (f": {_clip(e.rationale)}" if e.rationale else "")
                + "."
            )
            for cid in e.claim_ids:
                c = claims.get(cid)
                if c is not None and cid not in claim_ids:
                    claim_ids.append(cid)
                    sources.append(
                        SourceRef(claim_id=cid, source_url=c.source_url, quoted_span=c.quoted_span)
                    )
            for r in e.price_refs:
                prices.append(PriceWindow(ticker=r.ticker, start=r.start, end=r.end))
        if cell.null_ids:
            parts.append(f"Also declared no effect: {', '.join(cell.null_ids)}.")
    elif cell.status == "no_detectable_effect":
        parts.append(f"{head}: no detectable effect.")
        for eid in cell.null_ids:
            e = estimates[eid]
            parts.append(f"{eid} (by {e.created_by}): {_clip(e.rationale or 'no reason given')}.")
    else:
        shown = STATUS_TEXT[shown_status(cell.status, cell.held)]
        parts.append(
            f"{head}: {shown}"
            + (f" ({cell.note})" if cell.note and cell.note != shown else "")
            + "."
        )
        for eid, state in sorted(cell.held.items()):
            parts.append(f"{eid}: {STATUS_TEXT[state]} by the verifier panel.")
        for eid in cell.pending_ids:
            e = estimates[eid]
            parts.append(f"{eid}: {_clip(e.rationale or '')}.")
    for s in sources:
        parts.append(f'{s.claim_id}: {s.source_url} "{_clip(s.quoted_span)}".')
    for p in prices:
        parts.append(f"Price {p.ticker} {p.start.isoformat()} to {p.end.isoformat()}.")
    return Footnote(
        id=fid,
        kind="cell",
        text=" ".join(parts),
        claim_ids=claim_ids,
        estimate_ids=list(cell.estimate_ids),
        sources=sources,
        price_refs=prices,
    )


# ------------------------------------------------------------------ rendering


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(_cell(c) for c in cells) + " |"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    return [_row(header), "|" + "---|" * len(header), *(_row(r) for r in rows)]


def render_markdown(data: ReportData) -> str:
    out: list[str] = [f"# Research report: {data.scenario_id}", ""]
    out += [f"Run `{data.run_id}`, as of {data.as_of.isoformat()}.", ""]
    out += [f"## {QUESTION_HEADING}", "", data.question, ""]
    out += [f"## {SUMMARY_HEADING}", "", data.prose.get("summary") or NO_PROSE["summary"], ""]

    out += [f"## {PROBABILITY_HEADING}", ""]
    rows = []
    for p in data.probabilities:
        value = f"{_num(p.p)} [^{p.footnote}]" if p.p is not None else f"no price ({p.note})"
        rows.append([f"{p.contract_id}: {p.title}", p.venue, value, p.method or "none"])
    out += _table(["Driver", "Venue of record", "Probability (yes)", "Method"], rows)
    out.append("")

    out += [f"## {FORECAST_HEADING}", ""]
    rows = []
    for f in data.forecasts:
        label = f.target_id + (f" ({f.name})" if f.name else "")
        if f.status == "estimated" and f.mean is not None:
            mean = f"{_num(f.mean)} [^{f.footnote}]"
            interval = (
                f"{_opt(f.ci_low)} to {_opt(f.ci_high)} ({f.ci_level or 0:.0%}) [^{f.footnote}]"
            )
        else:
            mean = f"{STATUS_TEXT[f.status]} [^{f.footnote}]"
            interval = "none"
        status = f.status.replace("_", " ")
        if f.no_detectable_label:
            status += " (no detectable effect)"
        rows.append([label, status, mean, interval])
    out += _table(["Target", "Status", "Expected effect", "Interval"], rows)
    out.append("")

    out += [f"## {MATRIX_HEADING}", ""]
    out.append("Effect on each target if the outcome happens (mean ± sd).")
    out.append("")
    by_key = {(c.outcome_id, c.target_id): c for c in data.matrix}
    rows = []
    for oid, label in data.outcomes:
        row = [f"{oid}: {label}"]
        for t in data.targets:
            c = by_key.get((oid, t))
            if c is None:
                row.append("none")
            elif c.status == "estimated" and c.mean is not None and c.sd is not None:
                row.append(f"{_num(c.mean)} ± {_num(c.sd)} [^{c.footnote}]")
            else:
                row.append(f"{STATUS_TEXT[c.status]} [^{c.footnote}]")
        rows.append(row)
    out += _table(["Outcome", *data.targets], rows)
    out.append("")

    if data.discovery is not None:
        d = data.discovery
        out += [f"## {DISCOVERY_HEADING}", ""]
        out.append(
            f"{d.proposed} targets were proposed; {d.kept} were kept and {d.with_effect} showed "
            "a detectable effect."
            + (
                " The kept list was accepted automatically (non-interactive run)."
                if d.auto_accepted
                else ""
            )
        )
        if d.dropped:
            out += ["", "Dropped:"]
            out += [f"- {ticker}: {reason}" for ticker, reason in d.dropped]
        out.append("")

    out += [f"## {READING_HEADING}", "", data.prose.get("reading") or NO_PROSE["reading"], ""]
    out += [f"## {NOTES_HEADING}", ""]
    out += [f"- {n}" for n in data.notes] or ["- None."]
    out.append("")
    out += [f"## {EVIDENCE_HEADING}", ""]
    for e in data.evidence:
        out.append(
            f"- **{e.claim_id}** (confidence {e.confidence:.2f}, by {e.created_by}, published "
            f'{e.published_at.isoformat()}): {e.text} Quote: "{e.quoted_span}" '
            f"Source: {e.source_url}"
        )
    if not data.evidence:
        out.append("- No claims were written.")
    out.append("")
    out += [f"## {FOOTNOTES_HEADING}", ""]
    out += [f"[^{f.id}]: {f.text}" for f in data.footnotes]
    out.append("")
    return "\n".join(out)
