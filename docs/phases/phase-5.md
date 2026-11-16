# Phase 5 — Single-scenario frontend

Goal: a working UI for one scenario with the six views in `docs/design.md` §12, on top of a small API. A user can
watch a replay live, scrub back to any past moment, follow any number to its sources, and steer the run (pause,
budget, redirect a role, flag a claim).

Stack: **FastAPI** for the API (so a Next.js frontend can replace Streamlit later without backend changes) and
**Streamlit** for v1. Both run inside the dev container; VS Code forwards the ports.

Sessions: **5a** API → **5b** live feed + replay control → **5c** Streamlit views → **5d** operator actions + polish.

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
- Pydantic response models shared with the core models; no domain words in the API code.
- **Null in the API:** a `no_detectable_effect` cell has `status` and no `mean` field, never `0`.
- **Never return secrets or environment values**; a test asserts no response contains anything from the
  environment.
- `make api` runs uvicorn on port 8000.

## 5b. Live feed and replay control

- Control endpoints: `POST /runs` (start a replay of a scenario between two times, at a chosen speed, with
  `ORCH=rule|llm`), `POST /runs/{id}/pause`, `/resume`, `/step`, and `DELETE /runs/{id}` (stop).
- The replay runner from phase 3 runs in a background worker process; the API talks to it through the store and a
  small command table, so a page reload or API restart doesn't kill the run.
- Live feed: Server-Sent Events (`GET /runs/{id}/stream`) pushing new forecast versions, changelog entries, events
  and agent activity. (SSE is simpler than WebSocket and enough here; the design's "WebSocket" becomes SSE, so log
  that in `docs/decisions.md`.)

## 5c. Streamlit views — `app/`

`make app` runs Streamlit on port 8501 against the API. One page per view, with a shared sidebar for scenario,
run and the **time scrubber**.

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

- **Scrubbing:** moving the time scrubber re-queries every view with that `as_of`. Nothing from after that time
  may appear (an end-to-end test checks this).
- **Charts** follow the repo's chart conventions (Claude Code should load a dataviz guideline if one is available;
  otherwise: consistent colors per driver and per venue, intervals as bands, readable in light and dark mode).

## 5d. Operator actions

- Pause / resume a run; change the scenario's per-day budget; **redirect** a role by hand (sends a `redirect`
  directive through the same executor, tagged `source: user`); **flag a claim as wrong** (stores a flag, marks
  dependent estimates for re-verification, and sends a `user_edit` event).
- Every operator action is stored and shown in the activity view.

---

## Tests
- API tests with a store built from a scripted phase 3 replay: every endpoint, `as_of` correctness, null handling,
  no secrets in responses.
- Control endpoints: start → pause → step → resume → stop on a short `RuleOrchestrator` replay.
- Streamlit: smoke tests with Streamlit's `AppTest` for each page; one end-to-end test that scrubs to a past time
  and checks no later forecast version is shown.
- Operator actions go through the directive executor and are rejected when invalid.

## Out of scope for Phase 5
Overview board and link graph (phase 6), Next.js, authentication and multi-user (it runs locally, one person per
container), real data.

## Acceptance checklist
- [ ] All read, control and stream endpoints implemented and tested.
- [ ] Six Streamlit views working against a live synthetic replay.
- [ ] Time scrubber shows only the state at the chosen time.
- [ ] Every number in the UI links to its lineage and sources; nulls show as text.
- [ ] Pause, budget, redirect and flag-claim all work and are logged.
- [ ] `make api` and `make app` documented in `SETUP.md` (ports, how to open in the browser from the container).
- [ ] A 3–5 minute demo replay script (`scripts/demo.sh` or a doc) that a teammate can run.

## Phase 5 summary
_(Claude Code fills this in when the phase is done.)_
