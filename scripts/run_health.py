"""Health check of a replay run, with no forecast values (phase-7.md §7c plumbing check).

    uv run python scripts/run_health.py runs/<run_id> [--json]

Prints only what says whether the run worked, never a forecast, estimate, interval or status:

- the run: finished, days, degraded days, git commit;
- errors: failed LLM calls and failed tool calls, grouped by message;
- empty cells: outcome x target cells whose every estimate is still ``pending``, by reason, and
  targets with no forecast at all;
- budget fallbacks: directives rejected or turned into a ``noop`` because a budget was used up, and
  LLM-orchestrator decisions that fell back to the rules (by reason);
- look-ahead: ``point_in_time`` gate failures or flags, tool calls that asked for a later ``as_of``
  than the clock (clipped), and escalations whose reason mentions look-ahead or the future;
- the models that answered, by call count.

Exit status 0 when there is nothing to report in those sections, 1 otherwise (2: usage error).
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from harness.core.models import Forecast, ImpactTarget
from harness.runtime.pending import pending_cells
from harness.store import RunStore

LOOK_AHEAD = re.compile(
    r"look[- ]?ahead|future|after (the )?as_of|not yet (public|published)", re.I
)
# The code's words when a cap stops something ("the LLM budget for the day is used up (...)").
BUDGET = re.compile(r"budget.*used up|budget_exhausted", re.I)
SHORT = 160  # characters of a message kept when grouping


def _short(text: str | None) -> str:
    """One line, numbers as N (so "call 1", "call 2" group), at most SHORT characters."""
    one = re.sub(r"\d+", "N", " ".join((text or "").split()))
    return one if len(one) <= SHORT else one[: SHORT - 1] + "…"


def health(run_dir: Path) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads((run_dir / "run_manifest.json").read_text("utf-8"))
    run_id = manifest["run_id"]
    with RunStore.open(
        run_dir / "store.sqlite", scenario_id=manifest["scenario_id"], readonly=True
    ) as store:
        llm = store.logs.llm_calls(run_id=run_id)
        tools = store.logs.tool_calls(run_id=run_id)
        directives = store.logs.directives(run_id=run_id)
        escalations = store.logs.escalations(run_id=run_id)
        days = store.logs.replay_days(run_id=run_id)
        end = max([d.clock_time for d in days] or [store_time(llm, tools)])
        view = store.objects.as_of(end)
        cells = pending_cells(view, store, run_id, end)
        targets = {t.id for t in view.query(ImpactTarget)}
        forecast_targets = {f.target_id for f in view.query(Forecast)}

    budget_rejected = Counter(
        _short(e)
        for r in directives
        if r.status == "rejected"
        for e in r.errors
        if BUDGET.search(e)
    )
    budget_noops = Counter(
        _short(str(r.directive.get("reason")))
        for r in directives
        if r.kind == "noop"
        and r.source != "llm"  # the LLM may mention a low budget; only code-written noops count
        and BUDGET.search(str(r.directive.get("reason", "")))
    )
    fallbacks = Counter(
        _short(str(r.result.get("fallback_reason")))
        for r in directives
        if r.source == "rule_fallback" and r.round == 1
    )
    pit: dict[str, int] = {}
    for role, gates in (manifest.get("verification") or {}).get("gates_by_role", {}).items():
        for outcome, n in gates.get("point_in_time", {}).items():
            if outcome in ("fail", "flag"):
                pit[f"{role} {outcome}"] = n
    return {
        "run_id": run_dir.name,
        "store_run_id": run_id,
        "finished": manifest.get("finished"),
        "window": [manifest.get("start"), manifest.get("end")],
        "days": len(days),
        "degraded_days": manifest.get("degraded_days", []),
        "git_commit": manifest.get("git_commit"),
        "llm_calls": len(llm),
        "tokens": sum((c.tokens_in or 0) + (c.tokens_out or 0) for c in llm),
        "models": dict(Counter(c.model or "unreported" for c in llm)),
        "errors": {
            "llm_calls_failed": dict(Counter(_short(c.error) for c in llm if not c.ok)),
            "tool_calls_failed": dict(
                Counter(f"{c.tool}: {_short(c.error)}" for c in tools if not c.ok)
            ),
        },
        "empty_cells": {
            "pending_cells": len(cells),
            "by_reason": dict(Counter(_short(c.reason) for c in cells)),
            "targets_without_forecast": sorted(targets - forecast_targets),
        },
        "budget_fallbacks": {
            "rejected_directives": dict(budget_rejected),
            "budget_noops": dict(budget_noops),
            "orchestrator_fallbacks": dict(fallbacks),
        },
        "look_ahead": {
            "point_in_time_gate": pit,
            "clipped_as_of_requests": sum(1 for c in tools if c.as_of_requested is not None),
            "escalations": [
                {"id": e.id, "event_id": e.event_id, "reason": _short(e.reason)}
                for e in escalations
                if LOOK_AHEAD.search(e.reason)
            ],
            "escalations_total": len(escalations),
        },
    }


def store_time(llm: list[Any], tools: list[Any]) -> Any:
    times = [c.created_at for c in [*llm, *tools]]
    if not times:
        raise SystemExit("error: the run has no days and no calls yet")
    return max(times)


def problems(h: dict[str, Any]) -> list[str]:
    out = []
    if not h["finished"]:
        out.append("not finished")
    if h["degraded_days"]:
        out.append("degraded days")
    if any(h["errors"].values()):
        out.append("errors")
    if h["empty_cells"]["pending_cells"] or h["empty_cells"]["targets_without_forecast"]:
        out.append("empty cells")
    if any(h["budget_fallbacks"].values()):
        out.append("budget fallbacks")
    la = h["look_ahead"]
    if la["point_in_time_gate"] or la["clipped_as_of_requests"] or la["escalations"]:
        out.append("look-ahead signals")
    return out


def _block(title: str, data: dict[str, Any]) -> list[str]:
    lines = [f"{title}:"]
    for k, v in data.items():
        if isinstance(v, dict):
            lines.append(f"  {k}: {'none' if not v else ''}")
            lines += [f"    {n:>5}  {msg}" for msg, n in sorted(v.items(), key=lambda x: -x[1])]
        elif isinstance(v, list):
            lines.append(f"  {k}: {'none' if not v else len(v)}")
            lines += [f"    {x}" for x in v]
        else:
            lines.append(f"  {k}: {v}")
    return lines


def render(h: dict[str, Any]) -> str:
    lines = [
        f"run {h['run_id']} (store run id {h['store_run_id']}), commit {h['git_commit']}",
        f"window {h['window'][0]} -> {h['window'][1]}; finished: {h['finished']}; "
        f"days: {h['days']}; degraded days: {', '.join(h['degraded_days']) or 'none'}",
        f"LLM: {h['llm_calls']:,} calls, {h['tokens']:,} tokens; models: "
        + ", ".join(f"{m} {n:,}" for m, n in h["models"].items()),
        *_block("errors", h["errors"]),
        *_block("empty cells", h["empty_cells"]),
        *_block("budget fallbacks", h["budget_fallbacks"]),
        *_block("look-ahead", h["look_ahead"]),
    ]
    found = problems(h)
    lines.append(f"result: {'to look at: ' + ', '.join(found) if found else 'clean'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--json", action="store_true", help="print the counts as JSON")
    args = parser.parse_args(argv)
    if not (args.run_dir / "run_manifest.json").is_file():
        parser.error(f"no run_manifest.json in {args.run_dir}")
    h = health(args.run_dir)
    print(json.dumps(h, indent=2, sort_keys=True) if args.json else render(h))
    return 1 if problems(h) else 0


if __name__ == "__main__":
    raise SystemExit(main())
