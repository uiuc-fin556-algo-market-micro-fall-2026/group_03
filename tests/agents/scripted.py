"""Turn a YAML FakeLLM script (tests/fixtures/scripts/) into a FakeLLM function.

Format: ``{agent_id: [turn, ...]}``; a turn is a list of ``{tool_name: arguments}``. Later
files override earlier ones per agent id. When an agent's turns run out it calls declare_done.
The pseudo-tool ``null_rest: {reason}`` expands to ``declare_no_effect`` for every target of an
analyst's group that the turn has not addressed; outcome, targets and horizon come from the
analyst's own prompt, as a real model would read them.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

import yaml
from agents_samples import reply

from harness.llm.client import LLMRequest, LLMResponse

SCRIPTS = Path(__file__).resolve().parents[1] / "fixtures" / "scripts"


def _analyst_view(system: str) -> tuple[str, list[str], float]:
    outcome = re.search(r"Your outcome: (out_\w+):", system)
    mine = system.split("Your targets", 1)[1].split("Use horizon_days", 1)
    horizon = re.search(r"Use horizon_days: ([\d.]+)", system)
    assert outcome and horizon, "not an impact analyst prompt"
    return (
        outcome.group(1),
        re.findall(r"^- (tgt_\w+):", mine[0], flags=re.M),
        float(horizon.group(1)),
    )


class ScriptedLLM:
    def __init__(self, *names: str) -> None:
        self.turns: dict[str, list[list[dict[str, Any]]]] = {}
        for name in names:
            data = yaml.safe_load((SCRIPTS / name).read_text())
            self.turns.update(data)
        self.calls: list[tuple[str, int]] = []
        self._lock = threading.Lock()

    def __call__(self, req: LLMRequest) -> LLMResponse:
        agent, step = req.metadata["agent_id"], req.metadata["step"]
        with self._lock:
            self.calls.append((agent, step))
        turns = self.turns.get(agent, [])
        if step > len(turns):
            return reply(("declare_done", {"summary": f"{agent} finished its script"}))
        calls: list[tuple[str, dict[str, Any]]] = []
        for item in turns[step - 1]:
            [(name, args)] = item.items()
            if name != "null_rest":
                calls.append((name, args or {}))
                continue
            outcome, targets, horizon = _analyst_view(req.system)
            done = {a.get("target_id") for _, a in calls}
            for t in targets:
                if t not in done:
                    calls.append(
                        (
                            "declare_no_effect",
                            {
                                "outcome_id": outcome,
                                "target_id": t,
                                "reason": args["reason"],
                                "horizon_days": horizon,
                            },
                        )
                    )
        return reply(*calls)
