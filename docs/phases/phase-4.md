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
- [ ] Attributor applies the three-condition rule and excludes confounded windows.
- [ ] Bayesian combine + probability band + Monte Carlo, behind the `aggregation` flag.
- [ ] Joint outcomes via the copula ASSUMPTION, logged in `docs/decisions.md`.
- [ ] All verifier gates implemented and stored; revision loop and escalation work.
- [ ] Math tier passes all four checks over ≥ 20 seeds.
- [ ] Full-system tier run on ≥ 2 seeds and written up in the summary (pass or fail, honestly).
- [ ] `make check` green.

## Phase 4 summary
_(Claude Code fills this in when the phase is done.)_
