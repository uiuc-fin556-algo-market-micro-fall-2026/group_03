# Phase 5 — Single-scenario frontend

Goal: a working UI for one scenario with the six views in `docs/design.md` §12, plus the extra screens of mockup v2
(compare two dates, evidence graph, presentation mode), on top of a small API. A user can watch a replay live, scrub
back to any past moment, compare two moments, follow any number back to its sources, and steer the run (pause,
budget, redirect a role, flag a claim). This UI is the project's main demo, so polish is part of "done".

Stack: **FastAPI** for the API, and a **custom web frontend** that FastAPI serves itself: plain HTML, CSS and
JavaScript (ES modules), **no build step and no Node tooling**. This replaces Streamlit (decision 2026-11-16 in
`docs/decisions.md`). It runs inside the dev container; open it in the browser on the forwarded port.

**Design target: mockup v2,** *fin556 Research Console*
(<https://claude.ai/artifact/QDhr6tHb9wchbu6JZEssmZ>, ask the repo owner to share it). The committed reference is
`docs/mockups/`: a screenshot of every screen (`v2-*.png`, light and one dark), `design-tokens.css` (copy it into
`app/styles/tokens.css`) and `README.md` (what each screen must do). The finished UI must look and behave like it.
Its numbers are illustrative; the real ones come from the API.

Sessions: **5a** API → **5b** live feed + replay control → **5c** web views → **5d** Pick the winners + polish →
**5e** operator actions.

---

## 5a. API — `harness/api/`

- Read endpoints (all accept `as_of`, and return the state as it was at that time using the store's `as_of` reads):
  - `GET /scenarios`, `GET /scenarios/{id}`
  - `GET /scenarios/{id}/forecasts?as_of=` (current versions per target)
  - `GET /scenarios/{id}/matrix?as_of=` (outcome × target, with status per cell)
  - `GET /scenarios/{id}/claims?actor=&target=&as_of=` and `GET /claims/{id}` (with source URL and quoted span)
  - `GET /estimates/{id}/lineage` (the claims, market evidence, gate results and directives behind it)
  - `GET /scenarios/{id}/changelog`, `GET /scenarios/{id}/activity` (events, directives, tool and LLM calls, budget)
  - `GET /escalations`
  - `GET /scenarios/{id}/targets/{target}/graph?as_of=`: the evidence graph for one target (sources -> claims and
    market evidence -> outcome estimates -> forecast) as nodes and edges, including rejected claims and the
    forecast's arithmetic (probabilities used x conditional effects), all computed in code.
  - Forecasts carry their Monte Carlo **shape** (a small binned density from the stored draws, plus the 50/80/95
    intervals and the band-widening factor), so the UI draws belief curves without computing anything itself.
    Two-outcome forecasts can be bimodal: draw the bins, never a normal curve fitted to mean and sd.
  - Compare is two ordinary `as_of` reads plus `GET /scenarios/{id}/changelog?from=&to=`; no new math.
- Pydantic response models shared with the core models; no domain words in the API code.
- **Null in the API:** a `no_detectable_effect` cell has `status` and no `mean` field, never `0`.
- **Never return secrets or environment values**; a test asserts no response contains anything from the
  environment.
- `make api` runs uvicorn on port 8000.

**5a status (2026-11-18): read API done** (`harness/api/`, tests in `tests/api/`). Built as specified, plus:
- `GET /scenarios/{id}/drivers` (odds per venue, 7-day change, hourly series, event markers);
- `GET /sources/{id}` (document text with each claim's span offsets);
- `?run=` on every route.

The forecast shape is stored on the forecast when it is written (`Forecast.shape`), because the draws aren't
stored. Decisions: `docs/decisions.md`, the five 2026-11-18 "Forecast shape" and "API: …" entries.
Known gap: the mini fixture's market evidence never passes (three days of data), so a `combined` market-evidence
edge and a market-led cell are tested only at the quant level, not through the API. Check them on a
`make synth` replay in 5c.

## 5b. Live feed and replay control

- Control endpoints: `POST /runs` (start a replay of a scenario between two times, at a chosen speed, with
  `ORCH=rule|llm`), `POST /runs/{id}/pause`, `/resume`, `/step`, and `DELETE /runs/{id}` (stop).
- The replay runner from phase 3 runs in a background worker process; the API talks to it through the store and a
  small command table, so a page reload or API restart doesn't kill the run.
- Live feed: Server-Sent Events (`GET /runs/{id}/stream`) pushing new forecast versions, changelog entries, events
  and agent activity. (SSE is simpler than WebSocket and enough here; the design's "WebSocket" becomes SSE, so log
  that in `docs/decisions.md`.)

**5b status (2026-11-18): done.** Built:
- `harness/runtime/worker.py` (+ the `StepControl` hook in the replay runner);
- `harness/store/control.py` (`control.sqlite`);
- `harness/api/control.py` (`POST /runs`, pause / resume / step / `DELETE`, plus `GET /runs` and
  `/runs/{id}`, added for the top bar);
- `harness/api/stream.py` (SSE, resumable with `Last-Event-ID`);
- `harness/api/security.py` (Host / Origin / JSON-only guard, no CORS);
- `scripts/replay_worker.py`.

Decisions: "Replay control", "API: threat model", "Live feed: SSE", "API: the config hash of a capped run (5a
fix)". Known limits:
- stop is final;
- crash recovery redoes up to a simulated day;
- the stream follows runs started through the API; a `make replay` run is streamed as it stands, then ends.

## 5c. Web views — `app/`

`make app` runs FastAPI (uvicorn) on port 8000, serving the API under `/api` and the frontend at `/`. Bind to
`0.0.0.0` inside the container; the container publishes it as `127.0.0.1:8000` on the host only (see SETUP.md), so
it is never reachable from other machines. One app shell with a left rail (the views + run status + budget), a
sticky top bar with replay controls (play, pause, step, **Present**) and the **time scrubber**, and one view at a
time, chosen by the URL hash (`#overview`, `#matrix`, `#compare`, `#lineage`, …).

- **Files:** `app/index.html`, `app/styles/` (design tokens in one `tokens.css`), `app/js/` (one module per view
  plus shared `api.js`, `charts.js`, `format.js`). Charts are hand-drawn SVG, as in the mockup. If a library is
  ever needed, its file is saved under `app/vendor/` and served locally: **no CDN loads** (it must work offline and
  needs no firewall change).
- The frontend only talks to the API. It never reads data files, and it never computes forecasts itself.

1. **Scenario config:** shows the scenario. Editing it (question, targets, thresholds, budget) sends a `user_edit`
   event. For discovery runs, the candidate list with mechanisms and scores, with checkboxes to confirm targets.
2. **Live overview:** driver probability charts for each venue, with event markers; forecast per target with its
   80% interval; budget used today.
3. **Matrix:** outcome × target table; each cell shows mean and interval, or the words "no detectable effect";
   clicking a cell opens its lineage.
4. **Evidence explorer:** claims filtered by actor, target, source type and time; each shows the quoted span, the
   source link and `retrieved_at`; actor stance profiles.
5. **Agent activity:** a timeline of events → directives → role runs → tool calls → gate results, with tokens and
   budget. Escalation queue.
6. **Changelog:** material changes with their trigger and explanation, linked to lineage.
7. **Compare dates:** a second date slider against the scrubber date; odds then -> now; per target the belief curve
   then (dashed) and now (filled), the change, and why it changed (changelog entries between the two dates).
8. **Evidence graph:** for one target, the graph from the API drawn as columns joined by curved lines; click any
   box for its quote in the source text, its checks, or the forecast's arithmetic. Rejected claims in red, dashed.
9. **Present mode:** full screen (rail hidden), replays the season from its start and shows captions written **by
   code** from events and the changelog (no LLM call); an Exit button. This is what `scripts/demo.sh` opens.
- The activity view is titled **"AI reasoning"** and shows each directive's `reason` as the orchestrator's words.
- The mockup's "Scenario links" screen is phase 6; leave it out of the phase 5 navigation.

- **Scrubbing:** moving the time scrubber re-queries every view with that `as_of`. Nothing from after that time
  may appear (an end-to-end test checks this).
- **Charts** follow the repo's chart conventions (Claude Code should load a dataviz guideline if one is available;
  otherwise: consistent colors per driver and per venue, intervals as bands, readable in light and dark mode).

## 5c. Look and feel (the bar for "done")

The UI is part of what we present, so it has to look finished, not like a default dashboard. Match the mockup:
- **Tokens, not literals:** every color and font comes from `tokens.css`, with full light and dark palettes
  (follows the OS setting). Fonts: Space Grotesk (headings), Inter (text), JetBrains Mono (numbers), with system
  fallbacks; the font files are saved under `app/vendor/fonts/`.
- **Colors carry meaning:** one fixed color per driver everywhere; effects on a diverging blue (+) / red (−) scale
  with a neutral grey for "no detectable effect"; green/amber/red only for status (gate passed / warning / failed),
  always with an icon or word, never color alone.
- **Signature details from mockup v2:** big driver probabilities with 7-day change and sparkline; forecasts as
  **belief curves** with the 80% band shaded, visibly wider on thin or disagreeing markets; the matrix with its
  click-through lineage panel; the evidence graph's connecting lines; compare mode's dashed-then / filled-now
  curves; quotes with the claimed span highlighted inside the source text; rejected claims shown in red, not
  hidden; the scrubber track with event ticks; the future greyed out as "not yet known"; presentation captions.
- **Fonts:** the firewall blocks Google Fonts, so the font files can't be downloaded inside the container. At the
  start of 5c, ask the user to have the host-side session place Space Grotesk, Inter and JetBrains Mono (woff2,
  with their OFL licence files) under `app/vendor/fonts/`.
- **Motion:** pressing play animates the replay smoothly; nothing else moves on its own; `prefers-reduced-motion`
  is respected.
- **Works everywhere:** desktop and phone width (the rail becomes a tab strip), keyboard focus visible, no
  horizontal page scroll.

## 5d. Pick the winners and polish

**5d status (2026-11-18): done.** Built:
- **"Pick the winners" screen** (`#picks`; `app/js/views/picks.js`, logic in `app/js/whatif.js`) on a new endpoint,
  `GET /scenarios/{id}/what-if?picks=A:yes,B:no&as_of=` (`harness/api/whatif.py`).
  - It runs the replay's forecaster at `as_of` with the picked outcomes fixed (probability 1 or 0) and the others at
    their market odds, next to the market-odds forecast. Nothing is stored.
  - ASSUMPTION: the drivers that aren't picked are not conditioned on the picks through the copula (§16.5); the
    screen says so.
  - A picked driver keeps its band's random numbers (common random numbers), so the change is the picks' effect,
    not Monte Carlo noise.
  - It takes about 0.12 s per call on the full 8-target scenario (`scripts/time_what_if.py`).
- **"Scenario" screen renamed "Setup"** (`#setup`; `#scenario` links still work).
- **Polish:**
  - the "Odds so far" legend sits under its title;
  - a resolved contract's headline reads "Resolved: Yes/No", not "0%";
  - hourly time-axis labels for runs shorter than 3 days;
  - old runs answer 409 `old_run` with a clear message (the UI shows it), never 500;
  - the run summary exposes `step_seconds`, which the frontend uses.
- **Side-by-side review** against `docs/mockups/v2-*.png` (`runs/screens/api_test/`, the demo run). Clear defects
  were fixed: horizontal page scroll at phone width, belief curves spilling out of their plot, the phone tab strip,
  hours on compare's date pills, the quote highlight in dark mode, a doubled title in AI reasoning, and others (see
  the commit log). New browser tests: Pick the winners, and Present playing the whole run with captions.

Decisions: "API: runs made by an older version", "What-if picks", "The Scenario screen is now Setup".
Known gaps:
- the review's remaining design differences, listed in the session report (not changed);
- the 5c acceptance items still need a teammate's review of the screenshots and a run on a `make synth` replay.

## 5e. Operator actions

- Pause / resume a run; change the scenario's per-day budget; **redirect** a role by hand (sends a `redirect`
  directive through the same executor, tagged `source: user`); **flag a claim as wrong** (stores a flag, marks
  dependent estimates for re-verification, and sends a `user_edit` event).
- Every operator action is stored and shown in the activity view.

**5e status (2026-11-18): done.** Built:
- **Operator actions** on runs started through the API (`harness/runtime/operator.py`, `harness/api/control.py`):
  - change the per-day budget, between the per-event cap and the scenario's value;
  - redirect a role (a `redirect` directive through the executor, `source: user`);
  - flag a claim as wrong, and withdraw the flag.

  Each goes through `control.sqlite` with who and when, and is validated by code by the API (422) and again by the
  worker, which applies it at the replay clock, also while paused. It is recorded as a `user_edit` event, shown in
  AI reasoning and in the changelog (`operator_actions`).
- **Flags** (`ClaimFlag`, a new `claim_flags` table):
  - every estimate citing a flagged claim is held out of the forecast as "in review", any version, with
    verification on or off;
  - a cell left with no usable estimate shows its status, never a number;
  - the new `operator_flag` gate fails such estimates, so the panel sends them back to their proposer;
  - withdrawing the flag (a new version) releases them.
- **UI:**
  - an Operator card on the AI reasoning screen (budget and redirect forms, every action with queued / applied /
    rejected);
  - Flag as wrong / Withdraw flag on each claim card;
  - a browser test drives all four actions.
- **Polish:**
  - event labels on the odds chart (handled news, titles cut by code; published results);
  - driver/target chips on evidence cards;
  - optional `driver_labels` (yes/no words) in the scenario file, used by the matrix and Pick the winners;
  - Present captions with the hour, and the caption bar in the page flow on phones;
  - the rail's AI-reasoning count and the timeline both count events;
  - "Result published" on the scrubber's resolution tick, and both resolve times in Setup;
  - the rail background fills long pages;
  - Pick the winners asks the API to drop a pick a result contradicts (`on_resolved=drop`) instead of failing a
    request.
- **Screenshots** of every screen (light and dark, desktop and phone) on the rebuilt demo run (`runs/demo/api_test`),
  reviewed against `docs/mockups/v2-*.png`; clear defects fixed.

Decisions: "Operator actions", "Scenario file: optional outcome words (`driver_labels`, 5e)"; "What-if picks" updated.
Known limits:
- no authentication: every action is recorded as `user`;
- an estimate revised while a flag was active and escalated stays in the human review queue after the withdrawal;
- event labels are cut titles (an `event_labels` map in the scenario file can come later);
- a budget change does not change the executor's `extend` ceiling (still the scenario's `per_day`);
- from the screenshot review, not changed:
  - when two events are merged by the router, the changelog names only the handled one as the trigger (phase 3
    behaviour; changing it changes stored records);
  - evidence chips appear only on claims that an estimate cites;
  - the scrubber shows "Result published" for a result that is still after the scrubber time (its tick was
    already shown);
  - on phones, Present's controls wrap across two rows.


## 5g. Fixes from the stage 1 and stage 2a runs

**5g status (2026-11-23): built and tested on fixtures; not yet checked on a real run** (no LLM run was started in
5g). The fixes come from `runs/replay_20261123T162457Z_814a42` and `runs/replay_20261123T171244Z_1b9f14`. Built:
- **Pending cells are researched again:**
  - A role retries a failed LLM call once inside the run (`ROLE_LLM_RETRIES = 1`). The retry takes its own budget
    slot and counts toward the step cap.
  - The heartbeat tags cells whose every estimate is pending, and both orchestrators research them first.
  - Each cell gets at most 2 heartbeat attempts (`MAX_PENDING_RETRIES`). It then stays pending with "retries
    exhausted".
  - The heartbeat's tie-break compares the numbers in ids as numbers (`-6` before `-10`).
- **The reviewer's time:** both judges are told the review's time, not the run's start.
- **Escalations need a person:** accept or reject with a reason (a 5th operator action, recorded as a user edit).
  - Accept is refused when a code gate failed in the escalated review.
  - Rejected is final.
  - The queue shows each item's status, the reviewers' reasons gate by gate, and the verdict.
  - Runs not started through the API show the queue read-only. "Review mode" for them is a proposal in
    `docs/decisions.md`, not built.
- **The opening pass is counted:** it is a card in AI reasoning and counts on the rail. The rail adds the run's LLM
  calls next to "LLM budget today".
- **Budget fallbacks:**
  - The message names the event, day or run budget and its cap.
  - With a budget used up, the rule fallback skips roles that would stop at once, with one `noop` and one log line.

Decisions (docs/decisions.md, 2026-11-23): "The budget fallback says which budget…", "The reasoning reviewer is
told the review's time", "A role retries a failed LLM call once", "The heartbeat's order", "Pending cells at the
heartbeat", "The opening pass on the rail and in AI reasoning", "Resolving escalations", "Proposal, not built: a
review-mode worker".

Known limits:
- the old runs keep their records: their escalations for "look-ahead" were made with the wrong time and stay in the
  queue (read-only there);
- the API tests stage their escalations in a paused run's store (the API run has no user-edit file, so its scripted
  replay escalates nothing). The real panel path is tested in the replay (`tests/api/test_resolve_replay.py`);
- a cell whose analyst keeps failing still costs up to two heartbeat runs before it is left pending.

---

## Tests
- API tests with a store built from a scripted phase 3 replay: every endpoint, `as_of` correctness, null handling,
  no secrets in responses.
- Control endpoints: start → pause → step → resume → stop on a short `RuleOrchestrator` replay.
- Frontend logic (formatting, scrubber ↔ `as_of` mapping, null handling) unit-tested with Node's built-in test
  runner (`node --test`, no npm packages).
- One browser end-to-end test that loads the app, scrubs to a past time and checks no later forecast version is
  shown. ASSUMPTION until 5c: Playwright with Chromium installed when the container image is built (the firewall
  blocks downloading browsers later); log the choice in `docs/decisions.md`.
- Operator actions go through the directive executor and are rejected when invalid.

## Out of scope for Phase 5
Overview board and link graph (phase 6), a JavaScript framework or build step (Next.js, React, Vite),
authentication and multi-user (it runs locally, one person per container), real data, keyboard shortcuts or a
command palette (not wanted).

## Acceptance checklist
- [x] All read, control and stream endpoints implemented and tested.
- [ ] All nine screens working against a live synthetic replay, served by FastAPI with no build step and no CDN loads.
- [ ] **Matches mockup v2:** screenshots of every screen in light and dark mode, at desktop and phone width, compared
      side by side with `docs/mockups/v2-*.png` and reviewed by a teammate before the phase closes; differences
      fixed or agreed.
- [ ] Present mode runs the whole season start to finish with code-written captions and no errors.
- [x] Time scrubber shows only the state at the chosen time.
- [ ] Every number in the UI links to its lineage and sources; nulls show as text.
- [x] Pause, budget, redirect and flag-claim all work and are logged.
- [x] `make app` documented in `SETUP.md` (port, how to open it in the browser from the container, for both the
      VS Code route and `scripts/dev.sh`).
- [ ] A 3–5 minute demo replay script (`scripts/demo.sh` or a doc) that a teammate can run.

## Phase 5 summary
_(Claude Code fills this in when the phase is done.)_
