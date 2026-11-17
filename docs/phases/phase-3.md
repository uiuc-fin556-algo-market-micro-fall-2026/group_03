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
- [x] All five event kinds are produced from the dataset, with no future data.
- [x] Router debounce, dedupe, classify and context tests pass.
- [x] Directive executor validates and logs every directive; escalations are stored.
- [x] `RuleOrchestrator` and `LLMOrchestrator` share one interface; fallback works.
- [x] Forecast versions on every relevant event; probability-only updates use no LLM.
- [x] Changelog entries only on material changes.
- [x] `make replay` with checkpoints and resume; deterministic with fake or rule components.
- [x] `make check` green; one manual LLM replay done and summarised.

## Phase 3 summary

**Built** (sessions 3a–3e; details in docs/decisions.md):
- **Event sources (3a):** stateless market-move detector (move, persistence, liquidity floor, no
  unwinding), new documents, heartbeats, resolutions on the venue of record, user-edit scripts.
  Deterministic event ids; nothing read past the step time.
- **Router and bus (3b):** debounce by move chains (overlapping windows, same direction, within one
  threshold of the handled move), dedupe of documents and re-routed events, deterministic tags and
  context, an `event_routes` log; an asyncio bus that stores every event first and handles one event
  at a time. Router memory rebuilds from the store.
- **Directives and orchestrators (3c):** ten directive models; an executor that validates and logs
  every directive (`NEVER_GRANTABLE`: `submit_plan`, `submit_report`, `submit_changelog`,
  `submit_directives`); a role registry folded from the directive log; `RuleOrchestrator` and
  `LLMOrchestrator` behind one interface, with a fallback after two bad outputs or no budget; up to
  three rounds per event; an escalation queue.
- **Forecast versioning and changelog (3d):** re-weighting in code at event time (resolved drivers
  at p = 1 or 0), a new version only when something changed, material-change rules, one changelog
  entry per event (stored and in `changelog.md`), reporter-written only for research-driven material
  changes. Probability-only events cost no LLM call, under both orchestrators.
- **Replay runner (3e):** `make replay` with the research pass at `START`, per-event and per-day
  budgets on calls and tokens, degrading to rules when a day's budget is gone, daily checkpoints,
  resume, `run_manifest.json`, and a canonical store digest. Two runs, and a resumed run, give the same
  digest.

**Manual runs** (2026-11-17; `midterms_v1`, 2026-09-10 to 2026-09-24 around the first debate
(2026-09-17 01:00 UTC), step 1h, `MAX_LLM_CALLS=150`, `MAX_TOKENS=1500000`, run one after the other;
no `truth/` read):

| | `ORCH=llm` (`replay_20261117T183100Z_33dca3`) | `ORCH=rule` (`replay_20261117T184521Z_364270`) |
|---|---|---|
| LLM calls / tokens | 147 / 1,503,031 | 150 / 1,473,301 |
| of which the initial pass (day 1) | 101 calls | 97 calls |
| by role | researchers 76, analysts 47, orchestrator 19, planner 5 | researchers 89, analysts 50, reporter 7, planner 4 |
| budget used up at | 2026-09-17 09:00 (after the debate jump) | 2026-09-17 05:00 |
| events handled | 40 (23 new sources, 14 heartbeats, 3 moves) | 40 (same) |
| directives | LLM: 10 reruns, 10 noops; then 28 rule fallbacks ("LLM budget is used up") | 58 reruns, 39 noops |
| rejected directives | 0 | 1 ("the LLM budget for the day is used up", day 1 degraded) |
| escalations | 0 | 0 |
| changelog | 16 entries, none material, all code-written | 16 entries, 2 material (1 reporter-written, 1 code after the reporter ran out of budget) |
| final forecasts | 5 estimated, 3 no detectable effect, 0 pending estimates | same statuses, same signs, small differences in the means |

Observations:
- **The initial research pass takes most of the budget.** About two thirds of the 150 calls went to
  the pass at `START`. In the rule run the pass also used up day 1's 1M-token budget, so day 1 degraded
  at its first event. With these caps the second week (debate included) ran without LLM research in
  both runs; only code re-weighting continued. A useful replay of the debate needs a larger run cap or
  a cheaper start (for example a smaller research pass).
- **The LLM orchestrator was cost-aware and sensible:** it routed new documents to the right actor's
  researcher with narrow notes ("read only doc_0126; write a claim only if it's new"), refreshed the
  oldest estimate on heartbeats, and chose `noop` for documents that repeated known pledges or had no
  actor, citing the remaining budget. It never issued an invalid directive. It used fewer role
  reruns than the rules (10 against 58).
- **But each orchestrator call is expensive:** 19 calls used 249k tokens (about 13k each), mostly the
  state summary (19 instances plus the router's context). Trimming it is the obvious saving.
- **Changelog quality:** the one reporter-written entry (rule run, 2026-09-13 heartbeat) explained the
  pending-to-estimated change with the right estimate and claim ids and flagged a single-source,
  lower-confidence claim. Everything else was code-written, as designed.
- **The rule orchestrator usefully finished the initial pass:** in the rule run the start pass ran
  out of budget with analyst cells pending; heartbeat reruns of the oldest (pending) estimates
  completed them on 2026-09-13 and 2026-09-14, which produced the two material entries.

**Deferred:** market attributor, verifier panel, Bayesian combination and Monte Carlo intervals,
scoring against the synthetic truth (phase 4); frontend and API (phase 5); real data (phase 7);
parallel event handling.

**Known gaps:**
- **Fixed after the manual runs:** degrade mode started only when the *day's* budget was used up, so
  when the run cap ran out first (the LLM run), the rule fallback kept issuing reruns that stopped at
  once with `budget_exhausted`. A used-up run cap now degrades every remaining day too ("the LLM
  budget for the run is used up"). The manual runs above were made before this fix.
- **Probability-only events never reach the LLM** (3d Q1); phase 4 revisits this for the attributor.
- **The spec's "reporter writes every material change" wording** is relaxed for probability-only
  material changes, which get code-written entries (3d Q2).
- **New documents that mention no profiled actor wake no role** (3b); a code-only fix could route by
  ticker or company name.
- **The structured `changes` of a user edit are not applied** (3c); only the description reaches the
  planner.
- **Determinism holds at concurrency 1** (the replay default); with more concurrent role runs, call
  order and so the digest can differ.
- **Budget defaults are placeholders** for open question §16.3 (`max_llm_calls_per_event` 20,
  `max_llm_calls_per_day` 300, `per_event` 50k and `per_day` 1M tokens, a spawned instance's per-run cap =
  `per_event`), as is `material_mean_change` 0.5.
- **No changelog entry for the start**; forecast versions begin at the initial pass without one.
- `harness/runtime/orchestrator.py` reuses two private helpers of `harness/agents/runner.py`.
