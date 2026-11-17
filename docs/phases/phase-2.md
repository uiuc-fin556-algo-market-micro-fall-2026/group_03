# Phase 2 — One static research pass (v1 milestone)

Goal: given a Scenario and one `as_of` time, run the whole "plan → research → estimate → aggregate → report"
line once, with no events and no loop. The output is a Markdown report **in which every number traces to a sourced
claim or to price data**. This is the v1 success criterion in `docs/design.md` §15.

Builds on phase 1: core objects, `DataSource` interfaces, `ReplayClock`, synthetic data, `LLMClient`/`FakeLLM`.

Sessions: **2a** object store + scenario config → **2b** tool layer → **2c** role runner + roles →
**2d** aggregator + reporter + end-to-end run.

---

## 2a. Object store — `harness/store/`

- SQLite file per run directory (`runs/<run_id>/store.sqlite`), path from config. Postgres is later; keep SQL
  portable (no SQLite-only features beyond what SQLAlchemy Core or plain `sqlite3` with standard SQL gives).
- **Append-only.** One table per core object type, primary key `(id, version)`; a `current` view returns the
  latest version. Objects are stored as validated JSON plus indexed columns (`id`, `version`, `created_at`,
  `scenario_id`, and the object's main foreign keys).
- Repository API: `put(obj)` (rejects a version that isn't exactly latest + 1), `get(id, version=None)`,
  `history(id)`, `query(type, **filters)`, and `as_of(t)` reads, which return the latest version created at or
  before `t`. This is what makes scrubbing and replay possible later.
- Extra tables: `tool_calls` (role, tool, args, result summary, as_of, latency, ok/error), `llm_calls`
  (role, backend, tokens in/out, latency, error), `runs` (run_id, scenario, dataset manifest, git commit, config hash).
- Tests: version rules, `as_of` reads, round trip of every object type, and that nothing can update a row in place.

## 2a. Scenario config — `scenarios/` and `harness/core/scenario_config.py`

- Scenarios are YAML files, validated into the `Scenario` model. Domain words are allowed in these files only.
- `scenarios/midterms_2026_synthetic.yaml`: question ("How would control of the House, the Senate and the XX
  governorship affect these companies?"), the three synthetic driver contracts, the 8 synthetic tickers,
  default trigger rules and budget, and `dataset: data/synthetic/midterms_v1`.
- `scenarios/midterms_2026_discovery.yaml`: same drivers, **empty** targets, to exercise target discovery.
- Budget fields used in this phase: `max_llm_calls_per_run`, `max_tokens_per_run`, `max_steps_per_role`.

---

## 2b. Tool layer — `harness/tools/`

The only way agents touch data (CLAUDE.md rule 1).

- `registry.py`: each tool is a plain Python function with Pydantic input and output models. The registry builds
  the JSON schema from the input model and exposes `list_tools(role)` and `call(role, name, args, ctx)`.
- `ToolContext` carries `as_of`, `run_id`, `scenario_id`, the `DataSource`, the store and the budget meter.
  **The runtime injects `as_of`.** Agents may pass an earlier `as_of` to look back, never a later one: a later
  value is clipped to `ctx.as_of`, and the clip is logged.
- **Per-role permissions** in `permissions.py`, a table taken from `docs/design.md` §8. A call to a tool a role
  doesn't hold returns a structured "permission denied" result (the role can see it), and it is logged.
- Every call is written to `tool_calls`. Results are truncated to a size limit before going back to the LLM,
  with a `truncated: true` flag.
- Tools in this phase (names from design §8):
  - Market: `get_market_snapshot`, `get_market_history`, `search_markets`
  - Target: `get_price_history`, `get_factor_returns`, `company_lookup`
  - Research over `TextData`: `news_feed_query` and `web_search` (both map to `TextData.search` for now),
    `fetch_page` (`TextData.get`). `filings_search` and `voting_record` are registered but return
    "not available for this dataset".
  - Knowledge: `write_claim`, `query_claims`, `update_actor_profile`, `read_sibling_trail` (read-only view of
    claims and estimates written by other roles in this run)
  - Control: `propose_estimate`, `declare_no_effect`, `declare_done`, `report_to_orchestrator` (a no-op that
    only logs, until phase 3)
  - Analysis tools come in phase 4. `analog_search` may return an empty list in this phase.
- **`write_claim` enforces the source rule in code:** the `source_id` must be a document visible at `as_of`, and
  `quoted_span` must actually appear in that document's text (whitespace-normalised substring match). Otherwise
  the claim is rejected with a reason. This is the cheapest honesty gate there is, so it starts here.
- `propose_estimate` requires `status`, and `mean`/`sd` only when `status == "estimated"`, plus at least one
  supporting `claim_id` or a price-data reference. `declare_no_effect` stores an `ImpactEstimate` with status
  `no_detectable_effect` and a short reason.
- Tests: schema generation, `as_of` clipping, permission denial, claim rejection (wrong doc, future doc, quote not
  in doc), every call logged.

---

## 2c. Role runner and roles — `harness/agents/`

- `runner.py`: one generic loop for every LLM role: build the prompt → `LLMClient.complete` with the role's
  tools → run any tool calls through the registry → append the results → repeat, until `declare_done`, the step
  cap, or the budget cap. It returns a `RoleResult` (status, outputs, steps, tokens). The budget is checked
  **before** every LLM call; when it runs out, the role stops cleanly with status `budget_exhausted`.
- `prompts/<role>.md`: one prompt file per role, with a placeholder block for the scenario and context. Prompts
  must not contain domain words (they're generic; the scenario fills in the specifics). Each prompt tells the
  role to prefer `declare_no_effect` over a weak number, and to cite claim ids for every number.
- Roles in this phase:
  - **Planner**: turns a Scenario into outcomes (from the driver contracts; joint outcomes listed but marked
    for phase 4), actor profiles to build, a list of targets, and research tasks. **Target discovery** when
    `target_ids` is empty: proposes candidates, each with a mechanism and an initial score; candidates below a
    configurable score are dropped and logged with a reason; the rest are written as `pending` targets. In a
    non-interactive run, the remaining list is accepted automatically and the report says so; in phase 5 the
    user confirms it in the UI.
  - **Stance researcher** (one instance per actor): searches the text, writes claims, updates the actor profile.
  - **Impact analyst** (one per outcome × target group; group size configurable): reads stance profiles and
    claims (and sibling trails), proposes estimates or declares no effect.
- Order in this phase is fixed code, not an orchestrator: planner → all stance researchers → all impact analysts.
  Instances of the same role run concurrently up to `HARNESS_LLM_MAX_CONCURRENCY`.

## 2d. Aggregator, reporter, end-to-end — `harness/quant/aggregate.py`, `harness/agents/` (reporter)

- **Aggregator (code, v1 simple weighting):** for each target and outcome, combine the analyst estimates by
  evidence score (number of distinct supporting sources × claim confidence; formula in a docstring and in
  `docs/decisions.md`). Then compute the probability-weighted mean and variance with the mixture formula in
  design §9, step 1, using the current driver probabilities (mid of the venue of record — ASSUMPTION until open
  question 1 is settled; log it). The interval is normal-approximate for now; Monte Carlo comes in phase 4.
  A target where every outcome is `no_detectable_effect` gets a `Forecast` with that status and no number.
- **Reporter (LLM):** writes `runs/<run_id>/report.md` from the stored objects only. Sections: question and
  as_of; driver probabilities used; forecast table; conditional matrix (outcome × target, "no detectable effect"
  as text); for discovery runs, how many candidates were checked and how many showed an effect; evidence list.
  **Every number in the report has a footnote** pointing to claim ids, source URLs and quoted spans, or to the
  price series it came from.
- **Report check (code):** after the reporter writes, a checker parses the report and fails the run if any number
  in the forecast or matrix tables lacks a footnote, or any footnote points to a claim that doesn't exist. This
  makes the v1 criterion testable.
- Also write `runs/<run_id>/report.json` (the same content, structured) for the frontend later.
- CLI: `make run-static SCENARIO=scenarios/midterms_2026_synthetic.yaml AS_OF=2026-10-15T00:00:00Z`
  → `scripts/run_static.py`. Prints the run id, a budget summary and the report path.

---

## Tests (all with `FakeLLM`)

- **Scripted end-to-end run:** a `FakeLLM` script (in `tests/fixtures/scripts/`) drives every role through a
  realistic set of tool calls on the mini fixture dataset. The run finishes, the report passes the report check,
  and every stored claim passes the source rule.
- A role that tries a future `as_of`, a forbidden tool, or a claim with a quote not in the doc gets the right
  structured error, and the run continues.
- Budget cap: with `max_llm_calls_per_run` set low, the run stops cleanly, marks unfinished items `pending`, and
  the report says so.
- Discovery run: candidates below the score are dropped and counted in the report.
- Null handling: an all-null target shows "no detectable effect" in both report files, never 0.

## Manual runs (real LLM, your own login via the CLI backend)

- One static run on `midterms_2026_synthetic.yaml` with a small budget. Look at the report: are signs plausible
  against `truth.json`? Did the misleading docs fool it? Write 5–10 lines of observations in the phase summary.
  This is information for later phases, not a pass/fail gate.

## Out of scope for Phase 2
Events, router, orchestrator, directives, the market attributor and analysis tools, the verifier panel (except
the code-level source rule), Bayesian combination, Monte Carlo, frontend, real data.

## Acceptance checklist
- [ ] Store is append-only with working `as_of` reads; all call logs written.
- [x] Tool layer enforces `as_of`, permissions and the claim source rule in code, with tests.
- [ ] Planner, stance researcher, impact analyst and reporter run through the one generic runner.
- [ ] Target discovery works on the discovery scenario and the report gives the honest counts.
- [ ] `make run-static` produces `report.md` and `report.json`; the report check passes.
- [ ] Scripted end-to-end test passes with `FakeLLM`; `make check` is green with no network.
- [ ] One manual real-LLM run done and its observations written in the summary.
- [ ] `CLAUDE.md` layout and `SETUP.md` updated for new folders and make targets.

## Phase 2 summary
_(Claude Code fills this in when the phase is done.)_
