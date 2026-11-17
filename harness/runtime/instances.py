"""Registry of live role instances (phase-3.md §3c).

The registry is a **fold over the executed rows of the ``directives`` log**: every change to an
instance is an executed directive, written to the store before :meth:`RoleRegistry.apply` sees
it. So :meth:`RoleRegistry.from_store` rebuilds exactly the live state, and a resumed run needs
no extra table. Rejected directives change nothing.

What each executed directive does here:

- ``spawn`` creates the instance from its ``result`` (``tools``, ``token_cap``) and, when the
  result has a ``run``, records that run;
- ``rerun`` records a run (``result.run``);
- ``fire`` stops the instance; ``extend`` raises its per-run token cap;
- ``redirect`` sets its direction (the latest wins); ``broadcast`` queues a message for every
  live instance, delivered (and cleared) on the instance's next run;
- ``grant_tool`` / ``revoke_tool`` change its tool set.

An instance's own trail (tool and LLM calls, the objects it wrote) stays in the store under its
``agent_id``; the registry keeps the last summary and the written ids so a rerun can start from it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from harness.store import DirectiveRecord, RunStore

_ID = re.compile(r"^(?P<role>[a-z_]+)#(?P<n>\d+)$")


@dataclass(frozen=True)
class RoleInstance:
    instance_id: str
    role: str
    tools: frozenset[str]
    token_cap: int | None
    actor_id: str | None = None
    outcome_id: str | None = None
    target_ids: tuple[str, ...] = ()
    contract_id: str | None = None  # market_attributor (4b)
    status: Literal["live", "fired"] = "live"
    direction: str | None = None
    messages: tuple[str, ...] = ()
    runs: int = 0
    last_status: str | None = None
    last_summary: str | None = None
    written: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        """JSON-native view for the orchestrator's state summary."""
        return {
            "instance_id": self.instance_id,
            "role": self.role,
            "status": self.status,
            "actor_id": self.actor_id,
            "outcome_id": self.outcome_id,
            "target_ids": list(self.target_ids),
            "contract_id": self.contract_id,
            "tools": sorted(self.tools),
            "token_cap": self.token_cap,
            "runs": self.runs,
            "last_status": self.last_status,
            "last_summary": self.last_summary,
        }


@dataclass
class RoleRegistry:
    _by_id: dict[str, RoleInstance] = field(default_factory=dict)

    @classmethod
    def from_store(cls, store: RunStore, run_id: str) -> RoleRegistry:
        reg = cls()
        for rec in store.logs.directives(run_id=run_id, status="executed"):
            reg.apply(rec)
        return reg

    # ------------------------------------------------------------------ reads

    def get(self, instance_id: str) -> RoleInstance | None:
        return self._by_id.get(instance_id)

    def instances(self) -> list[RoleInstance]:
        return [self._by_id[k] for k in sorted(self._by_id)]

    def live(self) -> list[RoleInstance]:
        return [i for i in self.instances() if i.status == "live"]

    def live_for_actor(self, actor_id: str) -> RoleInstance | None:
        found = [i for i in self.live() if i.role == "stance_researcher" and i.actor_id == actor_id]
        return found[0] if found else None

    def live_for_cell(self, outcome_id: str, target_id: str) -> RoleInstance | None:
        found = [
            i
            for i in self.live()
            if i.role == "impact_analyst"
            and i.outcome_id == outcome_id
            and target_id in i.target_ids
        ]
        return found[0] if found else None

    def live_for_driver(self, contract_id: str) -> RoleInstance | None:
        found = [
            i for i in self.live() if i.role == "market_attributor" and i.contract_id == contract_id
        ]
        return found[0] if found else None

    def live_planner(self) -> RoleInstance | None:
        found = [i for i in self.live() if i.role == "planner"]
        return found[0] if found else None

    def next_id(self, role: str, also: Iterable[str] = ()) -> str:
        """``<role>#<n>`` one past the highest used, counting ``also`` (ids reserved this round)."""
        used = [
            int(m["n"])
            for k in (*self._by_id, *also)
            if (m := _ID.match(k)) is not None and m["role"] == role
        ]
        return f"{role}#{max(used, default=0) + 1}"

    # ------------------------------------------------------------------ the fold

    def apply(self, rec: DirectiveRecord) -> None:
        if rec.status != "executed":
            return
        d, res = rec.directive, rec.result
        if rec.kind == "broadcast":
            for inst in self.live():
                self._by_id[inst.instance_id] = replace(
                    inst, messages=(*inst.messages, d["message"])
                )
            return
        if rec.kind in ("escalate", "noop"):
            return
        iid = rec.instance_id
        if iid is None:
            raise LookupError(f"executed {rec.kind} directive without an instance id")
        if rec.kind == "spawn":
            inst = RoleInstance(
                instance_id=iid,
                role=d["role"],
                tools=frozenset(res.get("tools", [])),
                token_cap=res.get("token_cap"),
                actor_id=d.get("actor_id"),
                outcome_id=d.get("outcome_id"),
                target_ids=tuple(d.get("target_ids") or ()),
                contract_id=d.get("contract_id"),
            )
        else:
            found = self._by_id.get(iid)
            if found is None:
                raise LookupError(f"executed {rec.kind} directive for unknown instance {iid}")
            inst = found
        if rec.kind == "fire":
            inst = replace(inst, status="fired")
        elif rec.kind == "extend":
            inst = replace(inst, token_cap=(inst.token_cap or 0) + int(d["tokens"]))
        elif rec.kind == "redirect":
            inst = replace(inst, direction=d["instructions"])
        elif rec.kind == "grant_tool":
            inst = replace(inst, tools=inst.tools | {d["tool"]})
        elif rec.kind == "revoke_tool":
            inst = replace(inst, tools=inst.tools - {d["tool"]})
        run = res.get("run")
        if run is not None:
            new = [w for w in run.get("written", []) if w not in inst.written]
            inst = replace(
                inst,
                runs=inst.runs + 1,
                last_status=run.get("status"),
                last_summary=run.get("summary"),
                written=(*inst.written, *new),
                messages=(),
            )
        self._by_id[iid] = inst
