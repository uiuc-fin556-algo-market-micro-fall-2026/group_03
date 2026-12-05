"""Which targets a driver, or an outcome, applies to (7c v3 driver scopes). Plain functions.

A driver market with ``target_scope`` None applies to every target. An outcome applies to a
target when every driver among its components does.
"""

from __future__ import annotations

from collections.abc import Iterable

from harness.core.models import DriverMarket, Outcome


def scopes(markets: Iterable[DriverMarket]) -> dict[str, frozenset[str] | None]:
    """Contract id -> the target ids its driver applies to (None: every target)."""
    return {
        m.contract_id: None if m.target_scope is None else frozenset(m.target_scope)
        for m in markets
    }


def outcome_scope(
    outcome: Outcome, by_contract: dict[str, frozenset[str] | None]
) -> frozenset[str] | None:
    """The target ids ``outcome`` applies to (None: every target)."""
    out: frozenset[str] | None = None
    for cid in outcome.components:
        sc = by_contract.get(cid)
        if sc is not None:
            out = sc if out is None else out & sc
    return out


def applies(
    outcome: Outcome, target_id: str, by_contract: dict[str, frozenset[str] | None]
) -> bool:
    sc = outcome_scope(outcome, by_contract)
    return sc is None or target_id in sc
