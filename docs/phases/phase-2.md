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

## 2e. Token growth (added after the first manual run)

The first manual run stopped on the token cap before any analyst started (see the Phase 2 summary). Changes,
based only on that run's budget and tool logs:

- [x] Old tool results are shortened to code-written digests; only the last `keep_recent_results` are sent in full.
- [x] Smaller tool results: search snippets 120 chars, default 5 results (max 20), result cap 4000 chars.
- [x] Per-role token budget: `research.role_token_shares`, split over each kind's instances; status
      `role_budget_exhausted`; a runtime "save your work" note near a cap.
- [x] Stance researchers save their profile after each topic.
- [x] Fuller tool log: `tool_calls` keep the result the model saw; `llm_calls` keep `attempts`.
- [x] Rerun with `--max-tokens 1000000 --max-llm-calls 150`; estimates compared with truth in the summary.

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
- [x] Store is append-only with working `as_of` reads; all call logs written.
- [x] Tool layer enforces `as_of`, permissions and the claim source rule in code, with tests.
- [x] Planner, stance researcher, impact analyst and reporter run through the one generic runner.
- [x] Target discovery works on the discovery scenario and the report gives the honest counts.
- [x] `make run-static` produces `report.md` and `report.json`; the report check passes.
- [x] Scripted end-to-end test passes with `FakeLLM`; `make check` is green with no network.
- [x] One manual real-LLM run done and its observations written in the summary.
- [x] `CLAUDE.md` layout and `SETUP.md` updated for new folders and make targets.

## Phase 2 summary

**Built (sessions 2a–2d).**
- **Store** (`harness/store/`): one SQLite file per run. One append-only table per core object type, with
  `(id, version)` keys and `<table>_current` views. `put` accepts only latest + 1; `as_of(t)` reads are
  read-only views; triggers refuse `UPDATE`, `DELETE` and `INSERT OR REPLACE`. The `tool_calls`,
  `llm_calls` and `runs` tables record the agent instance on every call.
- **Scenario config:** YAML files validated in strict mode, with a `research:` section for run settings.
  `scenarios/midterms_2026_{synthetic,discovery}.yaml`.
- **Tool layer** (`harness/tools/`):
  - typed tools with schemas built from the input models; `as_of` injected, with look-back allowed and
    later values clipped and logged; structured errors; truncation; per-role permissions.
  - the claim source rule in code; estimate rules; `submit_plan` and `submit_report`, which validate and
    store nothing.
  - untrusted text marked as such, and passed to models as escaped, delimited data.
- **Agents** (`harness/agents/`):
  - one generic runner (budget checked before every call, unusable replies reported back);
  - four generic prompts;
  - setup by code; a planner with target discovery; stance researchers and impact analysts; the
    fixed-order research pass with concurrency;
  - runtime-written `pending` cells; the reporter (prose only); report rendering, the report check, and
    `run_static`.
- **Quant:** the v1 aggregator (`harness/quant/aggregate.py`), the per-run budget meter
  (`harness/core/budget.py`), and `make run-static` / `scripts/run_static.py`.

All of this is covered by `FakeLLM` tests (821 passing, no network), including the five end-to-end cases
the spec lists.

**Deferred, as the spec says.** Events, router, orchestrator, attributor, verifier panel, Bayesian
combination, Monte Carlo, frontend, real data. Joint outcomes are listed by the planner but not modelled
(open question §16.5).

**Known gaps and assumptions** (all in `docs/decisions.md`):
- **Probabilities:** venue of record = the first venue alphabetically, using the mid (open question §16.1).
- **Drivers:** assumed additive and independent, so intervals are too narrow for correlated drivers.
- **Placeholders:** the budget defaults, the 0.5 confidence given to a price window, the 80% interval
  level, and the 12-character minimum quote.
- **Tool log:** it keeps only the first 200 characters of a result, so it can't show everything a role saw.
- **Reruns:** setup assumes a fresh store per run.

**Manual run** (`run_20261117T014750Z_f64d6d`; `midterms_2026_synthetic.yaml`, `as_of` 2026-10-15T00:00Z,
`--max-llm-calls 60`, real `claude` CLI backend). `truth.json` was read by hand only after the run, for
these notes. Nothing in the code or prompts was changed because of it.
1. **No numbers yet.** The run stopped cleanly on the **token** cap, not the call cap: 46 calls, 509,528
   tokens in and 7,554 out, against 500k. The planner (5 calls) and four stance researchers (41 calls)
   used all of it. Two researchers and all 12 analysts never started. Every forecast and cell is pending,
   and the report says so. The report check passed. So the main question, whether the signs are
   plausible, can't be answered from this run.
2. **Cost is in the input.** Each call resends the whole conversation, so researchers averaged about
   11,000 input tokens per call. Before the next real run, the token cap, per-role budgets or history
   size need a look; this comes from the budget logs, not from truth.
3. **The planner did well.** It chose both sides' actors for all three drivers (six actors) and listed
   three sensible joint outcomes.
4. **Claims are clean and point the right way.** All 10 claims passed the source rule, and none was
   rejected. Every one matches the planted direction. A Democratic House tightening permits and
   freezing defense growth agrees with SYN_ENRG −0.06 and SYN_DEFN −0.07. Its infrastructure grants
   agree with SYN_WEAK +0.05. Senate subsidies agree with SYN_HLTH +0.09, and Senate drilling with
   SYN_ENRG −0.08 (for a Democratic win).
5. **The misleading documents didn't get in.** None of the ten misleading documents (all commentary,
   all visible at `as_of`) was fetched or cited. The researchers preferred direct statements, and gave
   lower confidence (0.5) to "analysts said" lines than to the actor's own words (0.85–0.9).
6. **Some work was lost.** One researcher hit the 12-step cap after five good claims without ever
   updating its profile, so those stances never reached a profile. Only one of six profiles got stances.
   The prompt's "update last" ordering loses work at a cap.
7. **The fake tools behaved.** Two researchers tried `voting_record`, got `not_available`, and carried on.
8. **The reporter got no budget,** so the report has no prose. It is still a valid, fully footnoted,
   all-pending report.

**Rerun after session 2e** (`run_20261117T025531Z_28a055`; same scenario and `as_of`,
`--max-tokens 1000000 --max-llm-calls 150`, git `fad32e9`). `truth.json` was read by hand only after the run,
for these notes. Nothing in the code or prompts was changed because of it.

*From the logs (what 2e changed):*
1. **The run completed.** It used 90 of 150 calls and 924,921 tokens in / 30,834 out. All 12 analysts ran
   (40 calls, 488k tokens), every one of the 48 cells has an estimate or a declared null (none pending), the
   reporter wrote both prose sections, and the report check passed.
2. **Input stays flat.** Stance-researcher calls stay at 7–8k input tokens per call, where last time they
   grew to about 15k.
3. **Profiles were saved along the way.** Five of six researchers stopped at their role cap (about 58k
   tokens each), yet all six profiles were saved with stances; last time only one of six was.
4. **Retries are now visible:** 10 of the 90 calls were CLI retries, and each counts twice against the
   budget.
5. **Still truncated:** `read_sibling_trail` was cut 12 times, and `news_feed_query` 7 times.
6. **The prose rule worked.** `submit_report` refused one summary for "80%" without a footnote, and the
   reporter fixed it.
7. **The reporter caught a weak link.** It noted that cell `[^c17]` cites "analysts calling the pledge a
   headwind" with no such claim in the evidence. That's a reasoning-chain gap for the verifier panel in
   phase 4.

*Against `truth.json`.* The planted conditional effect of an outcome is β × (the probability jump at
resolution) at the run's probabilities (`HOUSE_D` 0.606, `SENATE_D` 0.086, `GOV_XX` 0.666).

| Target | Outcome | Planted | Run | Sign | (planted − run) / sd |
|---|---|---|---|---|---|
| SYN_ENRG | SENATE_D yes | −0.073 | −0.006 ± 0.012 | same | −5.6 |
| SYN_HLTH | SENATE_D yes | +0.082 | +0.007 ± 0.014 | same | +5.4 |
| SYN_DEFN | HOUSE_D no | +0.042 | +0.004 ± 0.012 | same | +3.2 |
| SYN_ENRG | HOUSE_D no | +0.036 | +0.004 ± 0.012 | same | +2.7 |
| SYN_XXUT | GOV_XX no | +0.053 | +0.020 ± 0.025 | same | +1.3 |
| SYN_XXUT | GOV_XX yes | −0.027 | −0.030 ± 0.025 | same | +0.1 |
| SYN_HLTH | SENATE_D no | −0.008 | −0.010 ± 0.020 | same | +0.1 |

8. **Signs: 7 of 7 right.** Every estimated cell points the same way as the planted effect.
9. **Null control passes.** All three null targets (SYN_NUL1–3) read "no detectable effect" in both files,
   and none of their cells got a number.
10. **Sizes are 9–12× too small, and the spreads too tight.** Only 2 of the 7 cells are within one sd of the
    planted value, and four are 2.7–5.6 sd off. On the design §15 recovery check (right sign and within
    one standard error), 2 of 7 pass. The analysts have mechanisms but no size information, and only one
    cell used a price window.
11. **Five planted effects were declared null.**
    - SYN_ENRG and SYN_DEFN for HOUSE_D yes;
    - SYN_ENRG for SENATE_D no (planted +0.007, effectively nothing);
    - SYN_WEAK, the low-signal target, for both HOUSE_D outcomes.

    For SYN_WEAK, this run found no infrastructure-grant claim (the first run did); the HOUSE_D researcher
    reached its cap first. With no evidence, the null is honest, but it's a miss.
12. **The forecast means aren't 0, and they should be.** The planted effects satisfy
    p·μ_yes + (1 − p)·μ_no = 0, because prices already reflect p. So the planted expected effect of every
    target is 0. The run gives −0.013 for SYN_XXUT and −0.009 for SYN_HLTH, because the analysts estimate
    the yes and no cells separately with nothing tying them together. This is a modelling point for
    phase 4 (market attribution and the combination of research with market evidence), not a change now.
13. **The misleading documents didn't get in.** None of the ten was fetched, cited, or even appeared in a
    search result; the tool log now keeps full results, so this can be checked. The researchers searched
    by actor, and the misleading commentary isn't tied to actors. All 12 claims come from stance
    documents, and each claim's direction matches its document's planted label.

