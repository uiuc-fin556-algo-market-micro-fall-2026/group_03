# Phase 6 — Overview board and link graph (stretch)

Goal: the level above single scenarios (`docs/design.md` §12). All scenarios share one knowledge store; the board
shows global status, finds links between scenarios with code, and shows a target's combined expectation across
scenarios.

Needs at least two scenarios with stored runs. Use phase 9's second scenario, or a second synthetic scenario
config if phase 9 isn't done.

Sessions: **6a** shared store + link queries → **6b** combined target view → **6c** API + web overview page.

---

## 6a. Shared store and links — `harness/links/`

- Move from one SQLite file per run to one **shared store** for all scenarios (still SQLite; one file under `data/`,
  path in config). Runs and scenarios stay separate by `scenario_id` and `run_id`. Keep a migration script for old
  per-run stores.
- **Four link types, all code queries** (design §12):
  - Shared target: two scenarios with the same `target_id`.
  - Shared actor: the same actor profile cited by claims in two scenarios.
  - Correlated drivers: correlation of driver logit changes over their overlapping history, with a minimum overlap
    and a significance threshold.
  - Shared evidence: the same source (URL or content hash) cited independently in two scenarios.
- Each link has a strength (defined per type in a docstring) and pointers to its evidence.
- **Link notes (LLM):** a periodic job writes one sentence per link on what common factor it may reflect, with the
  evidence ids it used. Budget-capped; never changes link strengths.

## 6b. Combined target view — `harness/quant/combine_scenarios.py`

- For a target studied by several scenarios, combine each scenario's contribution into one expectation.
- **Double counting** (open question 8): ASSUMPTION for now: when two scenarios share a driver, it is counted once;
  correlated drivers across scenarios are combined with the same copula approach as phase 4, using the correlation
  from the link query. Log it in `docs/decisions.md`.
- Show each driver's contribution separately, so the combination can be inspected.

## 6c. API and overview page

- Endpoints: `GET /overview?as_of=` (global status), `GET /links?as_of=`, `GET /targets/{id}/combined?as_of=`,
  `GET /timeline?as_of=` (merged changelog).
- Web overview page (same frontend and look as phase 5) with the layout in design §12: global status at the top (scenarios running, events
  today, budget used, escalations), scenario cards on the left, the link graph in the centre (hand-drawn SVG network as in
  `docs/mockups/v2-scenario-links.png`, no chart library or CDN: nodes are scenarios, companies, people and sources;
  edges are links by type, width by strength; hovering or clicking a link card highlights its path and shows its
  evidence), the target view on the right, and the merged global timeline at the bottom, scrubbable.
- **New-scenario suggestions:** when several scenarios point at the same targets with conflicting direction or
  strength, list a suggestion to open a scenario on the combined effect. Suggestions only; nothing is created
  automatically.

## Tests
- Link queries on a hand-built two-scenario store with known links of each type (and no false links).
- Combined view doesn't double count a shared driver.
- Overview endpoints respect `as_of`.

## Acceptance checklist
- [ ] Shared store with migration; existing single-scenario views still work.
- [ ] Four link types with tests; link notes budget-capped.
- [ ] Combined target view with per-driver contributions; ASSUMPTION logged.
- [ ] Overview page with all five areas and scrubbing.

## Phase 6 summary
_(Claude Code fills this in when the phase is done.)_
