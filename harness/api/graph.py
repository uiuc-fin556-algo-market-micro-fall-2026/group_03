"""The evidence graph of one target at ``as_of`` (phase-5.md §5a), computed in code.

Columns: sources -> claims and market evidence -> "if each outcome happens" estimates (the
aggregator's cells, :func:`harness.api.queries.cells_at`) -> the forecast. Edges:

- ``quotes``: source -> claim (the claim quotes it);
- ``cites``: claim -> outcome estimate (an estimate in the cell cites the claim);
- ``combined``: market evidence -> outcome estimate (the cell combined it, design §9 step 3);
- ``not_used``: market evidence that did not pass (or was not accepted) -> its outcome estimates;
- ``weighted``: outcome estimate -> forecast, weighted by the outcome's probability.

**Rejected claims** are drawn, never hidden: a stored claim a failing ``source_check`` gate names,
and (ASSUMPTION, docs/decisions.md "API: evidence graph") a ``write_claim`` the tool refused that
was about an actor the target's cited claims are about, since a refused claim cites nothing.

**Arithmetic** (design §9 step 1) is computed from the cells at the forecast version's own time, so
it is what that version used: per driver, ``p(yes) mu(yes) + p(no) mu(no)``. A null cell adds
nothing to the math and is shown as "no detectable effect", never as 0.
"""

from __future__ import annotations

from typing import Any

from harness.api.evidence import citations, find_span, gate_rejections, refused_claims
from harness.api.models import (
    ArithmeticTerm,
    DriverArithmetic,
    ForecastArithmetic,
    GraphEdge,
    GraphNode,
    GraphOut,
    ScopedCell,
    ScopedDriverOut,
    ScopedEstimate,
)
from harness.api.queries import CellsAt, cells_at, meta, require_config, target_id
from harness.api.runs import ApiError, ReadAt
from harness.core.models import (
    Claim,
    DriverMarket,
    Forecast,
    ImpactEstimate,
    ImpactTarget,
    MarketEvidence,
    Outcome,
)
from harness.core.scenario_config import ScenarioConfig
from harness.data.interfaces import DataSource
from harness.quant.aggregate import Cell


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def _cell_details(c: Cell) -> dict[str, Any]:
    estimated = c.status == "estimated"
    return _clean(
        {
            "outcome_id": c.outcome_id,
            "mean": c.mean if estimated else None,
            "sd": c.sd if estimated else None,
            "method": c.method,
            "prior_mean": c.prior_mean,
            "prior_sd": c.prior_sd,
            "market_weight": c.market_weight,
            "estimate_ids": list(c.estimate_ids),
            "null_ids": list(c.null_ids) or None,
            "held": dict(c.held) or None,
            "note": c.note,
        }
    )


def _arithmetic(f: Forecast, at: CellsAt) -> ForecastArithmetic:
    drivers = []
    total = 0.0
    any_product = False
    for d in at.drivers:
        terms = []
        contribution = 0.0
        has = False
        for oid in (d.yes_outcome_id, d.no_outcome_id):
            p = f.probabilities_used.get(oid)
            if p is None:
                continue
            c = at.cells.get((oid, f.target_id))
            status = c.status if c is not None else "pending"
            if c is not None and status == "estimated" and c.mean is not None:
                product = p * c.mean
                contribution += product
                has = True
                terms.append(
                    ArithmeticTerm(
                        outcome_id=oid,
                        probability=p,
                        cell_status=status,
                        cell_mean=c.mean,
                        product=product,
                    )
                )
            else:
                terms.append(
                    ArithmeticTerm(
                        outcome_id=oid,
                        probability=p,
                        cell_status=status,
                        note="no detectable effect: adds nothing"
                        if status == "no_detectable_effect"
                        else "no number yet",
                    )
                )
        if not terms:
            continue
        drivers.append(
            DriverArithmetic(
                contract_id=d.contract_id,
                band_sd=f.probability_band_sd.get(d.contract_id),
                terms=terms,
                contribution=contribution if has else None,
            )
        )
        total += contribution
        any_product |= has
    if f.status == "estimated":
        note = (
            "analytic_mean = sum of p x mean over every outcome (design §9 step 1); the forecast's "
            "mean comes from the Monte Carlo draws, where the probability band can move it slightly"
            if f.method != "simple"
            else "analytic_mean = sum of p x mean over every outcome (design §9 step 1)"
        )
    elif f.status == "no_detectable_effect":
        note = "every outcome: no detectable effect, so the forecast has no number"
    else:
        note = "pending: an outcome probability or an estimate is missing"
    return ForecastArithmetic(
        forecast_id=f.id,
        version=f.version,
        status=f.status,
        method=f.method,
        drivers=drivers,
        analytic_mean=total if f.status == "estimated" and any_product else None,
        forecast_mean=f.mean,
        note=note,
    )


def _evidence_node(m: MarketEvidence, used: bool) -> GraphNode:
    return GraphNode(
        id=f"mev:{m.id}",
        kind="market_evidence",
        column=1,
        label=f"market reaction to {m.contract_id}",
        status=m.status,
        ref=f"{m.id}@v{m.version}",
        details=_clean(
            {
                "contract_id": m.contract_id,
                "venue": m.venue,
                "used": used,
                "beta": m.beta,
                "se": m.se,
                "beta_units": m.beta_units,
                "move_pts": m.move_pts,
                "n_windows": m.n_windows,
                "excluded_windows": len(m.excluded_windows),
                "placebo_p": m.placebo_p,
                "placebo_n": m.placebo_n,
                "note": m.note,
            }
        ),
    )


def graph(r: ReadAt, data: DataSource | None, target: str) -> GraphOut:
    cfg: ScenarioConfig = require_config(r)
    view = r.store.objects.as_of(r.as_of)
    tid = target_id(view, target)
    at = cells_at(view, cfg)
    if tid not in {t.id for t in at.targets}:
        raise ApiError(404, f"target {target!r} has no forecast at {r.as_of.isoformat()}")
    outcomes = {o.id: o for o in view.query(Outcome)}
    rejected = gate_rejections(view)
    cited = citations(view)
    nodes: dict[str, GraphNode] = {}
    edges: list[GraphEdge] = []

    # outcome estimates (column 2): one per cell of this target
    cell_ids: dict[str, str] = {}
    for d in at.drivers:
        for oid in (d.yes_outcome_id, d.no_outcome_id):
            c = at.cells.get((oid, tid))
            if c is None:
                continue
            nid = f"cell:{oid}"
            cell_ids[oid] = nid
            label = outcomes[oid].label if oid in outcomes else oid
            nodes[nid] = GraphNode(
                id=nid,
                kind="outcome_estimate",
                column=2,
                label=f"if {label}",
                status=c.status,
                details=_cell_details(c),
            )

    # claims (column 1) and their sources (column 0)
    estimates = {e.id: e for e in view.query(ImpactEstimate, target_id=tid)}
    claim_cells: dict[str, set[str]] = {}
    for e in estimates.values():
        if e.outcome_id in cell_ids:
            for cid in e.claim_ids:
                claim_cells.setdefault(cid, set()).add(cell_ids[e.outcome_id])
    actors: set[str] = set()
    for cid in sorted(claim_cells):
        claim = view.get(cid)
        if not isinstance(claim, Claim):
            continue
        actors |= set(claim.about)
        bad = cid in rejected
        _source_node(nodes, claim.source_id, claim.source_url, data, r)
        span = None
        if data is not None and not claim.source_id.startswith("mev_"):
            doc = data.text.get(claim.source_id, as_of=r.as_of)
            span = find_span(doc.text, claim.quoted_span) if doc else None
        nodes[f"claim:{cid}"] = GraphNode(
            id=f"claim:{cid}",
            kind="claim",
            column=1,
            label=claim.text,
            status="rejected" if bad else "accepted",
            rejected=bad,
            ref=cid,
            details=_clean(
                {
                    "quoted_span": claim.quoted_span,
                    "source_url": claim.source_url,
                    "confidence": claim.confidence,
                    "retrieved_at": claim.retrieved_at,
                    "published_at": claim.published_at,
                    "span": span.model_dump() if span else None,
                    "rejected_because": rejected.get(cid),
                    "cited_by": cited.get(cid),
                }
            ),
        )
        edges.append(
            GraphEdge(
                source=f"src:{claim.source_id}", target=f"claim:{cid}", kind="quotes", rejected=bad
            )
        )
        for cell in sorted(claim_cells[cid]):
            edges.append(GraphEdge(source=f"claim:{cid}", target=cell, kind="cites", rejected=bad))

    # refused claims about the same actors (column 1), with their intended source
    for i, x in enumerate(refused_claims(r)):
        if not x.about or not actors & set(x.about):
            continue
        nid = f"refused:{i}"
        nodes[nid] = GraphNode(
            id=nid,
            kind="claim",
            column=1,
            label=x.text or "(refused claim)",
            status="rejected",
            rejected=True,
            details=_clean(
                {
                    "refused": True,
                    "reason": x.reason,
                    "quoted_span": x.quoted_span,
                    "agent_id": x.agent_id,
                    "attempted_at": x.attempted_at,
                    "about": x.about,
                }
            ),
        )
        if x.source_id:
            _source_node(nodes, x.source_id, None, data, r)
            edges.append(
                GraphEdge(source=f"src:{x.source_id}", target=nid, kind="quotes", rejected=True)
            )

    # market evidence (column 1)
    used_refs = {c.market_evidence_ref for c in at.cells.values() if c.target_id == tid}
    for m in view.query(MarketEvidence, target_id=tid):
        ref = f"{m.id}@v{m.version}"
        used = ref in used_refs
        nodes[f"mev:{m.id}"] = _evidence_node(m, used)
        for d in at.drivers:
            if d.contract_id != m.contract_id:
                continue
            for oid in (d.yes_outcome_id, d.no_outcome_id):
                if oid in cell_ids:
                    edges.append(
                        GraphEdge(
                            source=f"mev:{m.id}",
                            target=cell_ids[oid],
                            kind="combined" if used else "not_used",
                        )
                    )

    # the forecast (column 3) and its arithmetic
    f = view.get(f"fct_{tid}")
    arithmetic = None
    if isinstance(f, Forecast):
        nodes["forecast"] = GraphNode(
            id="forecast",
            kind="forecast",
            column=3,
            label=f"forecast for {tid}",
            status=f.status,
            ref=f"{f.id}@v{f.version}",
            details=_clean(
                {
                    "mean": f.mean,
                    "ci_low": f.ci_low,
                    "ci_high": f.ci_high,
                    "ci_level": f.ci_level,
                    "method": f.method,
                    "held_estimates": dict(f.held_estimates) or None,
                }
            ),
        )
        for oid, nid in cell_ids.items():
            edges.append(
                GraphEdge(
                    source=nid,
                    target="forecast",
                    kind="weighted",
                    weight=f.probabilities_used.get(oid),
                )
            )
        at_version = cells_at(r.store.objects.as_of(f.created_at), cfg)
        arithmetic = _arithmetic(f, at_version)
    order = {"source": 0, "claim": 1, "market_evidence": 2, "outcome_estimate": 3, "forecast": 4}
    return GraphOut(
        meta=meta(r),
        target_id=tid,
        nodes=sorted(nodes.values(), key=lambda n: (n.column, order[n.kind], n.id)),
        edges=edges,
        arithmetic=arithmetic,
        scoped_drivers=_scoped_drivers(view, cfg, at, tid, outcomes, f) or None,
    )


def _scoped_drivers(
    view: Any,
    cfg: ScenarioConfig,
    at: CellsAt,
    tid: str,
    outcomes: dict[str, Outcome],
    f: object,
) -> list[ScopedDriverOut]:
    """7c v3: the scoped drivers that apply to this target, with the scenario's exposure fact,
    the forecast's odds, and each cell's estimates and reasoning (display only)."""
    target = view.get(tid)
    ticker = target.ticker if isinstance(target, ImpactTarget) else None
    titles = {m.contract_id: m.title for m in view.query(DriverMarket)}
    out = []
    for d in at.drivers:
        if d.target_scope is None or tid not in d.target_scope:
            continue
        scope = cfg.driver_scopes.get(d.contract_id)
        fact = scope.targets.get(ticker) if scope is not None and ticker else None
        cells = []
        for oid in (d.yes_outcome_id, d.no_outcome_id):
            c = at.cells.get((oid, tid))
            ests = []
            for eid in c.estimate_ids if c is not None else ():
                e = view.get(eid)
                if not isinstance(e, ImpactEstimate):
                    continue
                ests.append(
                    ScopedEstimate(
                        estimate_id=e.id,
                        outcome_id=e.outcome_id,
                        status=e.status,
                        mean=e.mean,
                        sd=e.sd,
                        method=e.method,
                        rationale=e.rationale,
                        claim_ids=list(e.claim_ids),
                        created_by=e.created_by,
                    )
                )
            estimated = c is not None and c.status == "estimated"
            cells.append(
                ScopedCell(
                    outcome_id=oid,
                    label=outcomes[oid].label if oid in outcomes else oid,
                    status=c.status if c is not None else "pending",
                    mean=c.mean if estimated and c is not None else None,
                    sd=c.sd if estimated and c is not None else None,
                    estimates=ests,
                )
            )
        p = f.probabilities_used.get(d.yes_outcome_id) if isinstance(f, Forecast) else None
        out.append(
            ScopedDriverOut(
                contract_id=d.contract_id,
                title=titles.get(d.contract_id, d.contract_id),
                exposure_fact=fact,
                probability=p,
                cells=cells,
            )
        )
    return out


def _source_node(
    nodes: dict[str, GraphNode],
    source_id: str,
    url: str | None,
    data: DataSource | None,
    r: ReadAt,
) -> None:
    nid = f"src:{source_id}"
    if nid in nodes:
        return
    doc = None
    if data is not None and not source_id.startswith("mev_"):
        doc = data.text.get(source_id, as_of=r.as_of)
    nodes[nid] = GraphNode(
        id=nid,
        kind="source",
        column=0,
        label=doc.title if doc else source_id,
        status=None if doc or source_id.startswith("mev_") else "not visible at as_of",
        ref=source_id,
        details=_clean(
            {
                "source_url": doc.source_url if doc else url,
                "source_type": doc.source_type if doc else None,
                "published_at": doc.published_at if doc else None,
            }
        ),
    )
