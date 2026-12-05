"""Run setup: plain code that runs before the planner (phase-2.md §2c, decisions "Research pass").

From the scenario config and the data visible at ``as_of`` it stores:

- the ``Scenario``;
- one ``DriverMarket`` per driver contract (``mkt_<contract>``), covering every venue that quotes
  it; its ``venue`` is the venue of record (ASSUMPTION, open question §16.1): the configured
  ``venue_of_record``, else the first venue alphabetically;
- the two marginal ``Outcome``s of each driver: ``out_<contract>_yes`` and ``out_<contract>_no``;
- one ``ImpactTarget`` per configured ticker (``tgt_<ticker>``), with the name and attributes of
  the entity whose ``ticker`` attribute matches, when there is one.

Everything is stamped ``created_at = as_of``. Joint outcomes are the planner's (phase 4).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from harness.core.models import (
    DriverMarket,
    ImpactTarget,
    Outcome,
    Resolution,
    Scenario,
)
from harness.core.scenario_config import ScenarioConfig, driver_market_id, target_id
from harness.core.timeutils import ensure_utc
from harness.data.interfaces import ContractInfo, DataSource
from harness.store import ObjectStore

PRICE_LOOKBACK = timedelta(days=3650)  # "has any price data at all" window


class SetupError(ValueError):
    """The scenario cannot be run at this ``as_of`` (e.g. a driver is not open yet)."""


def outcome_id(contract_id: str, yes: bool) -> str:
    return f"{Outcome.ID_PREFIX}{contract_id}_{'yes' if yes else 'no'}"


@dataclass(frozen=True)
class SetupResult:
    scenario: Scenario
    as_of: datetime
    driver_markets: list[DriverMarket]
    contracts: dict[str, ContractInfo]  # contract id -> its info on the venue of record
    outcomes: list[Outcome]
    targets: list[ImpactTarget]  # configured targets (empty in a discovery run)
    notes: list[str] = field(default_factory=list)
    evidence: list[ContractInfo] = field(default_factory=list)  # 7c v3: evidence_contracts open

    @property
    def discovery(self) -> bool:
        return not self.scenario.target_ids


def has_prices(data: DataSource, ticker: str, as_of: datetime) -> bool:
    return not data.prices.get_bars(ticker, as_of - PRICE_LOOKBACK, as_of=as_of).empty


def build_target(
    data: DataSource, ticker: str, as_of: datetime, *, extra: dict[str, object] | None = None
) -> ImpactTarget:
    """An ImpactTarget for ``ticker``, described by its entity when the data has one."""
    metadata: dict[str, object] = {}
    for entity in data.entities.search(ticker, as_of=as_of):
        if entity.attributes.get("ticker") == ticker:
            metadata = {
                "name": entity.name,
                "entity_id": entity.entity_id,
                "attributes": dict(entity.attributes),
            }
            break
    if extra:
        metadata = {**metadata, **extra}
    return ImpactTarget(
        id=target_id(ticker),
        created_at=as_of,
        target_id=ticker,
        kind="asset",
        ticker=ticker,
        metadata=metadata,
    )


def set_up(
    cfg: ScenarioConfig, *, data: DataSource, store: ObjectStore, as_of: datetime
) -> SetupResult:
    as_of = ensure_utc(as_of)
    notes: list[str] = []
    open_contracts = data.markets.list_contracts(as_of=as_of)
    markets: list[DriverMarket] = []
    contracts: dict[str, ContractInfo] = {}
    outcomes: list[Outcome] = []
    for cid in cfg.driver_contract_ids:
        venues = sorted((c for c in open_contracts if c.contract_id == cid), key=lambda c: c.venue)
        if not venues:
            raise SetupError(f"driver contract {cid!r} is not open at {as_of}")
        wanted = cfg.research.venue_of_record
        chosen = next((c for c in venues if c.venue == wanted), None) if wanted else venues[0]
        if chosen is None:
            raise SetupError(f"driver contract {cid!r} is not quoted on {wanted!r} at {as_of}")
        contracts[cid] = chosen
        resolution = (
            Resolution(value=chosen.resolution, resolved_at=chosen.resolved_at)
            if chosen.resolution is not None and chosen.resolved_at is not None
            else None
        )
        markets.append(
            DriverMarket(
                id=driver_market_id(cid),
                created_at=as_of,
                contract_id=cid,
                venue=chosen.venue,
                title=chosen.title,
                outcome_id=outcome_id(cid, True),
                resolves_at=chosen.resolves_at,
                resolution=resolution,
                target_scope=(
                    [target_id(t) for t in cfg.driver_scopes[cid].targets]
                    if cid in cfg.driver_scopes
                    else None
                ),
            )
        )
        words = cfg.driver_labels.get(cid)  # phase 5e: the scenario's own words, if any
        outcomes.append(
            Outcome(
                id=outcome_id(cid, True),
                created_at=as_of,
                label=words.yes_label if words else chosen.outcome_label,
                components={cid: True},
            )
        )
        outcomes.append(
            Outcome(
                id=outcome_id(cid, False),
                created_at=as_of,
                label=words.no_label if words else f"not: {chosen.outcome_label}",
                components={cid: False},
            )
        )

    targets = []
    for ticker in cfg.target_tickers:
        target = build_target(data, ticker, as_of)
        if not target.metadata:
            notes.append(f"target {ticker}: no entity in the data")
        if not has_prices(data, ticker, as_of):
            notes.append(f"target {ticker}: no price data at {as_of}")
        targets.append(target)

    store.put(cfg.scenario)
    for obj in (*markets, *outcomes, *targets):
        store.put(obj)
    return SetupResult(
        scenario=cfg.scenario,
        as_of=as_of,
        driver_markets=markets,
        contracts=contracts,
        outcomes=outcomes,
        targets=targets,
        notes=notes,
        evidence=evidence_contracts(cfg, open_contracts),
    )


def at_time(cfg: ScenarioConfig, s: SetupResult, data: DataSource, as_of: datetime) -> SetupResult:
    """``s`` shown at ``as_of``: the scenario block's time, and (7c v3) the evidence contracts
    open by then (a contract's first trade can come after the run's start)."""
    if not cfg.evidence_contracts:
        return replace(s, as_of=as_of)
    return replace(
        s, as_of=as_of, evidence=evidence_contracts(cfg, data.markets.list_contracts(as_of=as_of))
    )


def evidence_contracts(cfg: ScenarioConfig, contracts: list[ContractInfo]) -> list[ContractInfo]:
    """The scenario's evidence contracts among ``contracts``, in the config's order, one venue
    each (the first alphabetically). A contract not open yet is left out (7c v3)."""
    out = []
    for cid in cfg.evidence_contracts:
        venues = sorted((c for c in contracts if c.contract_id == cid), key=lambda c: c.venue)
        if venues:
            out.append(venues[0])
    return out


def scenario_block(cfg: ScenarioConfig, s: SetupResult) -> str:
    """The ``{{scenario}}`` block shared by every role prompt."""
    lines = [f"Question: {s.scenario.question}", f"Current time (as_of): {s.as_of.isoformat()}", ""]
    lines.append("Driver contracts and their outcomes:")
    for m in s.driver_markets:
        info = s.contracts[m.contract_id]
        lines.append(f"- {m.contract_id}: {info.title} (venue of record {m.venue})")
        if m.target_scope is not None:  # 7c v3
            scope = ", ".join(m.target_scope) or "none"
            lines.append(f"  applies only to these targets (others have no term for it): {scope}")
        for o in s.outcomes:
            if m.contract_id in o.components:
                lines.append(f"  - outcome {o.id}: {o.label}")
    lines.append("")
    if cfg.evidence_contracts:  # 7c v3: prices to read, never drivers
        lines.append(
            "Other contracts, evidence only (not drivers; read them with the market tools):"
        )
        for c in s.evidence:
            lines.append(f"- {c.contract_id}: {c.title}: {c.outcome_label}")
        lines.append("")
    if s.discovery:
        lines.append("Targets: the scenario lists no targets (target discovery).")
    else:
        lines.append("Targets:")
        for t in s.targets:
            name = t.metadata.get("name")
            lines.append(f"- {t.id}: {t.ticker}" + (f" ({name})" if name else ""))
    lines.append("")
    lines.append(f"Horizon of every estimate: {cfg.research.horizon_days:g} day(s).")
    return "\n".join(lines)
