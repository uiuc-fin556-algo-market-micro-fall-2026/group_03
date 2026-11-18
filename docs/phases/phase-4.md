# Phase 4 — Attribution, verification, full math, scoring vs synthetic truth

Goal: add the quantitative core and the honesty gates. The market attributor learns from price reactions without
over-attributing; the verifier panel checks everything before it reaches the forecast; the aggregator moves to
precision-weighted (Bayesian) combination with Monte Carlo intervals; and an evaluation harness scores the system
against the synthetic ground truth with the four checks in `docs/design.md` §15.

Sessions: **4a** analysis tools → **4b** market attributor → **4c** Bayesian combine + Monte Carlo + joint
outcomes → **4d** verifier panel → **4e** evaluation harness.

---

## 4a. Analysis tools — `harness/quant/` (exposed through `harness/tools/`)

All pure code with unit tests on simulated data where the answer is known.

- **Clock alignment:** driver probabilities are hourly and 24/7; target bars are hourly in market hours only.
  `align_driver_to_bars` computes Δp over each bar interval, and the first bar after a closed period gets the
  whole Δp accumulated while the market was closed. This is easy to get wrong, so test it directly.
- `factor_regression`: OLS of target returns on Δp and factor returns, with HAC (Newey–West) standard errors.
  Returns β, se, t, the residual series and the factor loadings.
- `event_study`: abnormal returns in a window around an event time, after factor adjustment.
- `placebo_test`: repeats the same estimate on N random non-event windows of the same length (seeded) and returns
  the empirical distribution and p-value of the real estimate against it.
- `bootstrap_ci`: block bootstrap for a statistic over a time series.
- **Confounded-window detector:** flags windows where a driver move coincides with a factor move larger than
  `confound_factor_sd` (the system can't see the truth, so it flags these from data). Flagged windows are excluded
  from attribution and listed in the output.
- Lead-lag and bias decomposition are phase 8.

## 4b. Market attributor — `harness/agents/` (role) + `harness/quant/attribution.py`

- Wakes on `market_move` events (router classification from phase 3).
- **Code first:** for each target that depends on the moved driver, run `factor_regression` on the history up to
  `as_of`, excluding confounded windows, plus `placebo_test`. Report β **only if all three conditions in
  design §9, step 2 hold**: the move is past the trigger threshold, the residual effect is significant after
  factor controls, and the placebo test shows no comparable effect. Otherwise report "no detectable market
  evidence", which is different from "no effect".
- **LLM wrapper:** reads the numbers and writes a short interpretation as a claim with a price-data reference
  (not a document source), and flags anything odd (e.g. thin liquidity, β sign opposite to the research prior).
  It can't change the numbers.
- Output: a market-evidence record `{target, driver, beta, se, n_windows, excluded_windows, placebo_p, passed}`,
  stored and versioned.

## 4c. Bayesian combine, Monte Carlo, joint outcomes — `harness/quant/`

- **Precision-weighted combination** (design §9, step 3): the analyst estimate is the prior and the market β the
  likelihood. For a binary driver, β maps to the gap between the two outcomes' conditional effects; the mapping is
  written out in a docstring and in `docs/decisions.md`. Only market evidence that passed the attributor's tests
  is combined. A large se gives it a small weight automatically.
- **Probability band:** the outcome probability is drawn from a band whose width comes from the bid–ask spread
  and the cross-venue gap (design §9, step 1), so thin markets widen the interval.
- **Monte Carlo intervals:** sample the probability band and each outcome's conditional distribution; report the
  mean and the 50/80/95% intervals. Seeded, so results are reproducible. Replaces the phase 2 normal approximation.
- **Joint outcomes** (open question 5): ASSUMPTION for now, a Gaussian copula on driver logits with the correlation
  estimated from the history of logit changes up to `as_of`. Log the choice. Implement it behind an interface so a
  later "price the combination directly" option can replace it.
- Switch the aggregator from phase 2's simple weighting to this method behind a config flag
  (`aggregation: simple | bayesian`), keeping both.

## 4d. Verifier panel — `harness/verify/`

Every proposed estimate change above `verify_threshold` goes through the gates in design §10 before it can reach
the forecast. Code gates run first, then LLM judges only if those pass.

| Gate | Type | Implementation here |
|---|---|---|
| Point-in-time guard | Code | Already in the tool layer; here, re-check that every cited claim and data point was visible at `as_of` |
| Source check | Code | Already in `write_claim`; here, re-check the cited claims still exist and are valid |
| Reasoning-chain review | LLM judge | Reads the estimate, its claims and the analyst's trail; returns pass / revise with specific objections |
| Independent double estimate | LLM + code | A second impact analyst instance, **with no access to the first's trail or sibling trails**, estimates the same cell. Code compares them; disagreement above `double_estimate_threshold` goes to escalation |
| Placebo-timestamp test | Code | Uses the attributor's placebo result for any market evidence used |
| Overconfidence check | Code | Flags an interval that narrowed without new claim ids, or an estimate resting on fewer than `min_independent_sources` distinct sources |
| Honest null | Code | `no_detectable_effect` passes through without a number |
| Human escalation | Code | Large changes, conflicting high-confidence claims, or the same gate failing 3 times in a row |

- A failure goes back to the proposing role with the reasons (design §7), up to `max_revisions`; then it is
  escalated. Every gate result is stored, so the frontend can show why something did or didn't reach the forecast.
- To control cost, the double estimate runs only on changes above `double_estimate_min_change` and on a random
  sample of the rest (rate in config).
- Calibration tracking (Brier and coverage on resolved items) feeds the orchestrator from phase 8; in this phase,
  just log per-role results for later.

## 4e. Evaluation harness — `harness/eval/`

Scores the system against `truth/` (the only non-test code allowed to read it, besides the generator).

- **Two tiers, to keep cost sane:**
  - **Math tier (no LLM, many seeds):** run detector → attributor → Bayesian combine with a fixed, deliberately
    uninformative prior, across ≥ 20 synthetic seeds. This tests the quantitative core cheaply.
  - **Full-system tier (real LLM, few seeds):** a full replay with the LLM orchestrator on 2–3 seeds, budget-capped,
    run manually.
- **The four checks** (design §15):
  - Recovery: every non-zero effect has the right sign, and the posterior mean is within one se of the truth.
  - Null control: every zero-effect target ends as "no detectable effect".
  - Coverage: 80% intervals contain the true value 75–85% of the time across seeds.
  - Confounding: no β attributed from macro-shock windows (check the excluded-window lists against truth).
- Extra diagnostics (reported, not pass/fail): how the low-signal target `SYN_WEAK` came out; how many misleading
  documents ended up cited by an accepted estimate; LLM calls and tokens per event; gate failure counts.
- `make score RUN=<run_id>` and `make score-math SEEDS=20` write `runs/<run_id>/score.md` and `score.json`.

---

## Tests (no real LLM)
- Each analysis function on simulated series with known answers (including the clock-alignment edge cases).
- The attributor passes, fails and reports "no detectable market evidence" in the right cases; confounded
  windows are excluded.
- Bayesian combine: a noisy β barely moves the prior; a precise β moves it a lot; with no market evidence the
  result equals the prior.
- Monte Carlo is reproducible with a seed, and the band widens as the spread widens.
- Every verifier gate has pass and fail tests; the double-estimate instance can't read the first instance's trail
  (permission test).
- **`make score-math SEEDS=20` meets all four checks**: this is a test in `make check` only if it runs in under
  ~2 minutes; otherwise it is a separate `make eval` target that must pass before closing the phase.

## Manual runs
- Full-system tier on 2–3 seeds. Record the four checks, the diagnostics, LLM calls and how long it took.

## Out of scope for Phase 4
Frontend, real data, lead-lag and sentiment work, cross-scenario links, using calibration to re-weight roles.

## Acceptance checklist
- [x] Analysis tools with known-answer tests, including clock alignment.
- [x] Attributor applies the three-condition rule and excludes confounded windows.
- [x] Bayesian combine + probability band + Monte Carlo, behind the `aggregation` flag.
- [x] Joint outcomes via the copula ASSUMPTION, logged in `docs/decisions.md`.
- [x] All verifier gates implemented and stored; revision loop and escalation work.
- [ ] Math tier passes all four checks over ≥ 20 seeds.
- [ ] Full-system tier run on ≥ 2 seeds and written up in the summary (pass or fail, honestly).
- [x] `make check` green.

## Phase 4 summary

Closed by the user after session 4g with **two acceptance items not met**: the math tier does not
pass all four checks, and the full-system tier was not run (its budget was never approved).
Details of every decision are in `docs/decisions.md` (entries "Analysis tools" to "Session 4g
evaluation").

**Built** (sessions 4a–4g):
- **Analysis tools (4a):** clock alignment, factor regression with HAC errors, event study, window
  placebo, block bootstrap, confounded-window detector; known-answer tests.
- **Market attributor (4b, revised in 4f/4g):** the three-condition rule in code, the LLM only
  words passed evidence. Final method: every driver in one regression with the factors; all
  history up to `as_of` (ASSUMPTION: a stable beta, to revisit for real data in phase 7);
  confounded bars excluded across drivers; condition 3 a circular time-shift placebo on the
  regression's t (1000 shifts); Holm–Bonferroni across the targets of each attribution.
- **Bayesian combine, probability band, Gaussian-copula joint outcomes, Monte Carlo intervals
  (4c)**, behind `aggregation: simple | bayesian`; `min_prior_sd` 0.02, judged on midterms seeds
  and kept.
- **Verifier panel (4d):** code gates first, then the reasoning reviewer and the sampled
  independent double estimate; revision loop, escalation, "awaiting review"; only accepted
  versions reach the forecast.
- **Evaluation harness (4e–4g):** truth read only through `harness/eval/truth_access.py`; the
  math tier (`make eval`, `FIRST_SEED`, `CALIBRATION`), the full-tier scorer (`make score`),
  interval diagnostics, the mid-vs-last check, replay forks (`FROM_RUN`), dataset overrides
  (`DATASET`), `make synth SEED`, event ids on every LLM call, a trimmed orchestrator state
  (about 18% fewer tokens per call).

**Final math-tier result** (fresh seeds 40–59, run once, `runs/eval_math_20261118T024458Z_midterms_v1/`):

| Check | Result |
|---|---|
| Recovery | **FAIL.** 77 of 100 effect cells found, **0 wrong signs**, within-1-se share 0.74 (line 0.60). The 23 misses: 18 cleared both raw conditions and failed only Holm (the price of family-wise control across 8 targets); 4 failed the raw conditions; 1 (SYN_XXUT × governor, seed 53) never had an attribution, because the governor contract never moved 5 points within an hour in that seed. |
| Null control (rate) | **PASS.** 1 of 180 null-target cells (0.6%), line 5%. |
| Coverage, posterior gap | **PASS.** 81.5% (66/81); over every effect cell, passed or not, 84.9%. |
| Coverage, combined forecast | **FAIL as conservative.** 91.2% (146/160), above the 75–85% band. Cause (4f, verified by SBC, ablations and a pure-math simulation): the prior treats an outcome pair's errors as independent, so for drivers with small true effects the noise alone separates the two outcomes and the predictive mixture is wider than the truth's spread. The band, the copula and the Monte Carlo are not the cause; nothing was changed. |
| Confounding | **PASS.** All 78 shock bars with a driver move past the trigger were excluded in every version. |

Earlier runs, for the record (each on fresh seeds, methods fixed in advance): 4e (seeds 0–19,
window placebo, 60-day history) recovery FAIL with 76 misses; 4f (seeds 20–39, shift placebo,
all history, all drivers) recovery 7 misses but null control 11/180 under "every".

**Deviations from the spec and design §15**, each logged with its reason:
1. **Recovery rule:** "within one se for every effect" became "no missed effect, no wrong sign,
   and at least 60% within one se" (a calibrated se puts only ~68% within one se).
2. **Null control as a rate:** at most 5% of null-target cells, instead of "every" (a per-cell
   test at level alpha cannot give "every" over 180 cells).
3. **Holm–Bonferroni** across the targets of each attribution, on `max(p_residual, p_placebo)`.
4. **1000 placebo shifts** (was 200), so p can reach Holm's strictest threshold.
Also changed in phase 4 (logged, not deviations from the spec's checks): the attributor's placebo
(event windows -> circular time shift), its history (60 days -> all), and one regression for all
drivers.

**Post-hoc sensitivity analysis (reported only, NOT adopted; the rule is Holm):** the same seeds
40–59 with Benjamini–Hochberg instead of Holm (`analysis.multiple_testing: bh` in a scenario copy
under `runs/sensitivity_bh/`, `runs/sensitivity_bh/eval_math_20261118T025241Z_midterms_v1/`):
recovery FAIL with **85 of 100 found** (15 missed, 0 wrong signs, within share 0.75); null control
PASS at **2.2%** (4/180; all zero cells 1.4%, every version 1.3%); gap coverage PASS 80.0%;
combined 91.2% (unchanged); confounding PASS.

**Deferred / known gaps:**
- **Full-system tier not run.** Scorer, fork and eval scenario are built and tested; the budget
  (estimated 5–7M tokens per seed uncapped; a staged plan of a 3.5M-token stage 1) awaits
  approval. The real cost of a double estimate (`A`) is still unmeasured.
- **Recovery fails on power** under Holm; the remaining choices (another multiple-testing rule, a
  power line) are the user's.
- **The combined interval over-covers** for the reason above; options (correlated cell errors, a
  null-leaning gap prior, judging effect targets only) are listed in `docs/decisions.md`.
- **A single shared jump cannot separate drivers** in the joint regression; attribution relies on
  each driver moving on its own at some point, and a driver that never moves past the trigger is
  never attributed (seed 53).
- **"All history" assumes a stable beta**; revisit for real data in phase 7.
- Short histories (fewer than about 160 eligible shifts) cannot pass Holm's first threshold for 8
  targets.
- Beta under-coverage was ruled out as a mid-vs-last mismatch; per-cell coverage over 20 seeds
  is noisy (about ±9 points).
- A harmless `RuntimeWarning` (exp overflow in `band.py`'s logit back-transform) appears in the
  full parallel test run only.

