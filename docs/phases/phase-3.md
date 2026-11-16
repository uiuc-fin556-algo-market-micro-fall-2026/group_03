# Phase 3 — Event-driven loop on replayed events

Goal: turn the static pass into the loop from `docs/design.md` §7. A replay walks the clock through a dataset;
probability moves, new documents, heartbeats, user edits and resolutions become events; the router cleans them up;
an orchestrator decides which roles to wake; and the forecast is versioned after every event.

Builds on phase 2 (store, tool layer, role runner, roles, aggregator, reporter).

Sessions: **3a** event sources + detector → **3b** router + bus → **3c** directives + orchestrators →
**3d** forecast versioning + changelog → **3e** replay runner, checkpoints, budgets.

---

## 3a. Event sources — `harness/runtime/sources.py`, `harness/runtime/detector.py`

Each source reads only through the `DataSource` interfaces at the clock's current time.

- **Market-move detector (code):** on each clock step, compares a driver's probability now with its value at
  the start of the trigger window. It emits `market_move` when `|Δp| ≥ min_move_pts`, the move persists past the
  debounce window, and volume in the window is above the liquidity floor (design §14, thin liquidity). The
  probability is the mid of the venue of record (same ASSUMPTION as phase 2). The payload has the driver, p before
  and after, the window, the spread, the cross-venue gap and volume.
- **New source:** emits `new_source` for each document whose `published_at` falls in the step, with the
  `actor_ids` it mentions.
- **Heartbeat:** every `heartbeat_hours` (config).
- **Resolution:** when a contract's `resolved_at` passes.
- **User edit:** injected by the replay runner from a script file (and by the API in phase 5).
- Tests: on synthetic data, debate/scandal jump days produce `market_move` events; tiny moves and low-volume
  stretches don't; no event is ever emitted for data after the clock time.

## 3b. Router and bus — `harness/runtime/router.py`, `harness/runtime/bus.py`

- **Bus:** an in-process asyncio queue. Every event is stored before it is handled. Handling one event runs to
  completion before the next one starts (simple and deterministic; parallelism happens inside an event, across roles).
- **Router (code):**
  - Debounce: merges `market_move` events on the same driver inside the debounce window into one.
  - Dedupe: drops a `new_source` for a document already handled.
  - Classify: tags each event with the roles it probably concerns (e.g. `new_source` mentioning actor A → the
    stance researcher for A; `market_move` on driver D → the targets that depend on D).
  - Attach context: current snapshot, recent Δp, related actors and targets, the latest forecast version, and
    budget remaining.
- Tests: debounce and dedupe cases; classification is deterministic.

## 3c. Directives and orchestrators — `harness/runtime/directives.py`, `harness/runtime/orchestrator.py`

- **Directive schema** (Pydantic, one model per kind): `spawn`, `fire`, `extend`, `redirect`, `broadcast`,
  `grant_tool`, `revoke_tool`, `rerun`, `escalate`, `noop` (design §8). Each has the fields it needs and a short
  `reason`.
- **Directive executor (code):** validates every directive before acting on it. For example: `grant_tool` only for
  tools in the registry; `extend` never past the per-day budget; `spawn` only for known role types with a valid
  target. An invalid directive is rejected and logged, and the orchestrator is told why. Executed directives are
  stored.
- **Role instances:** a registry of live role instances (role type, scope, tools, budget used, status). `spawn`
  creates one and `fire` stops it. A role instance keeps its own trail in the store, so a `rerun` can start from it.
- **Two orchestrators behind one interface:**
  - `RuleOrchestrator` (code): fixed rules. A `market_move` re-aggregates the affected targets and wakes nothing.
    A `new_source` wakes the stance researcher for that actor, then the impact analysts whose actors changed.
    A heartbeat refreshes the oldest estimate. A user edit re-runs the planner. Used in tests, as a baseline, and as
    the fallback when the LLM budget is used up.
  - `LLMOrchestrator`: reads the routed event, state summary and budgets, and returns directives as structured
    output. Its output goes through the same executor. If the LLM fails or returns nothing valid twice, it falls back to
    `RuleOrchestrator` for that event and logs it.
- **Escalation queue:** an `escalate` directive (or a later gate failure) writes an item to an `escalations` table
  with the reason and links. Nothing blocks on it in replay; it is shown in phase 5.

## 3d. Forecast versioning and changelog — `harness/runtime/forecasting.py`

- **Re-weighting is code, not LLM.** When only probabilities changed, the aggregator recomputes each affected
  forecast with the new probabilities, and a new `Forecast` version is stored. No LLM call is needed for this,
  which keeps most events cheap.
- After any event that changed estimates, the affected forecasts are re-aggregated too.
- **Material change:** the mean moved by more than `material_mean_change` (in units of the forecast's sd), a status
  changed (e.g. estimated ↔ no detectable effect), or an interval stopped or started containing zero. Then the
  reporter writes a changelog entry: trigger, what changed, and why, with links to the event, the directives and
  the new claims or estimates. Non-material changes get a one-line code-written log entry and no LLM call.
- Changelog entries are stored objects and also appended to `runs/<run_id>/changelog.md`.

## 3e. Replay runner and budgets — `harness/runtime/replay.py`, `harness/runtime/budget.py`

- `make replay SCENARIO=… START=… END=… STEP=1h ORCH=rule|llm` → `scripts/replay.py`.
- The runner advances the `ReplayClock`, collects events from the sources, routes them and handles them one by one.
  Every tool call in an event uses `as_of = event time`, which is never later than the clock.
- **Budgets in code:** per event and per day (simulated day), on LLM calls and tokens. When a role or event runs
  out, it stops cleanly; when the day's budget is used up, the runner switches to `RuleOrchestrator` with no LLM
  roles until the next simulated day, and logs it.
- **Checkpoints:** after each simulated day, save the clock time and the store; `--resume <run_id>` continues
  from the last checkpoint. With `FakeLLM` or `RuleOrchestrator`, a resumed run gives the same result as an
  uninterrupted one.
- A `run_manifest.json` per run: dataset manifest, scenario hash, git commit, orchestrator kind, budgets, start/end.

---

## Tests (no real LLM)
- **Full synthetic replay** with `RuleOrchestrator` and a scripted `FakeLLM` over the whole timeline finishes,
  and two runs with the same seed give identical stores (compare hashes).
- Point-in-time: across a full replay, no tool call has `as_of` later than the clock (assert from `tool_calls`).
- Budgets are never exceeded; a run with a tiny daily budget degrades to the rule orchestrator and still finishes.
- Probability-only events create a new forecast version with **zero** LLM calls.
- Invalid directives are rejected with reasons; the `LLMOrchestrator` falls back after two bad outputs.
- Resume from a checkpoint gives the same final state as an uninterrupted run.

## Manual runs (real LLM, CLI backend, budget-capped)
- Replay 2–4 simulated weeks around a debate day with `ORCH=llm`. Compare against `ORCH=rule`: number of LLM
  calls, changelog quality, and any directives the executor rejected. Write the observations in the summary.

## Out of scope for Phase 3
Market attributor and analysis math, verifier panel, Bayesian combination, Monte Carlo, scoring vs truth,
frontend, real data, parallel event handling.

## Acceptance checklist
- [ ] All five event kinds are produced from the dataset, with no future data.
- [ ] Router debounce, dedupe, classify and context tests pass.
- [ ] Directive executor validates and logs every directive; escalations are stored.
- [ ] `RuleOrchestrator` and `LLMOrchestrator` share one interface; fallback works.
- [ ] Forecast versions on every relevant event; probability-only updates use no LLM.
- [ ] Changelog entries only on material changes.
- [ ] `make replay` with checkpoints and resume; deterministic with fake or rule components.
- [ ] `make check` green; one manual LLM replay done and summarised.

## Phase 3 summary
_(Claude Code fills this in when the phase is done.)_
