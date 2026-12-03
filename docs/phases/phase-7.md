# Phase 7 — Recorded 2026 midterm data and a replay on it

Goal: replace the synthetic dataset with **recorded real data** from the 2026 midterms (June–November 2026),
written in the canonical format from phase 1, then run the same replay on it and evaluate honestly. Because the
format is the same, nothing above the data layer should change. If something must, that's a bug in an earlier
phase, so log it and fix it there.

**Timing:** 7a and 7b need only phase 1, and should start right after it, in parallel with phases 2–5. Sources may
limit or remove history, so find out what exists and save it early. 7c needs phase 4.

Sessions: **7a** source survey + firewall + raw download → **7b** mapping, cleaning, canonical dataset →
**7c** frozen config, replay, evaluation → **7d** (optional) read-only live adapter.

---

## 7a. Source survey, firewall, raw download — `scripts/download_*.py`, `harness/data/recorded/`

**Survey first, code second.** Before writing any downloader, Claude Code writes `docs/data-sources.md` with one
section per source: what history it offers (start date, frequency), rate limits, authentication, **terms of use
and what may be stored** (full text vs summary vs quoted span only, per design §11), and the exact domains needed.
The team reviews it. Check every API's *current* documentation; don't rely on memory.

| Data | Needs | Candidates to evaluate |
|---|---|---|
| Driver markets | Price history for House control, Senate control, and one or more governor races, on both venues; bid/ask if available, else trades or last price; volume | Kalshi and Polymarket public market-data APIs |
| Target prices | Bars for the chosen companies; hourly if possible, daily is acceptable | What the university provides (e.g. WRDS), or a market-data vendor's free or student tier |
| Factors | Broad market, sectors, rates, volatility | ETF proxies (broad index ETF, sector ETFs, a Treasury ETF or yield series, a volatility index) from the same price source |
| Text | Dated statements, platforms and news about the candidates and parties, with a reliable `published_at` | Official campaign and party pages, press releases, archived snapshots with timestamps (e.g. web archive), an open news-event database; check each one's licensing |
| Entities | Company sector, HQ state, revenue exposure | Public filings and company profiles |

- **Firewall:** the container blocks these domains by default. Propose the exact additions to `init-firewall.sh`
  in the survey doc and **ask the user before changing it** (CLAUDE.md "Do not"). Record the change in
  `docs/decisions.md`.
- **API keys** for any source go in `.env` as `HARNESS_<SOURCE>_API_KEY`, with matching empty entries in
  `.env.example` and a line in `SETUP.md`. Never in code, logs or the dataset.
- **Raw download:** each downloader saves the untouched responses to `data/raw/<source>/<date>/` (gitignored), with
  a `retrieved_at` timestamp and the request parameters, and is resumable and polite (rate limits, caching, a clear
  user agent). Re-running a downloader skips what's already saved.

## 7b. Mapping, cleaning, canonical dataset — `harness/data/recorded/build.py`

- **Contract mapping:** `scenarios/midterms_2026_real.contracts.yaml` lists the real contracts used per venue and
  maps each to the scenario's drivers. **A human reviews and signs off on this file** (contract wording differs
  between venues, so "the same event" needs checking). It records each contract's real settlement time.
- **Target selection:** before looking at any post-June price data, choose the target list in
  `scenarios/midterms_2026_real.yaml`: companies with a plausible exposure and their mechanism, **plus negative-
  control companies with no plausible political exposure**. Write down the reason for each. (This plays the role
  that planted nulls play in the synthetic data.)
- **Build:** convert raw → canonical tables (`markets/`, `prices/`, `factors/`, `entities/`, `text/`), with
  `manifest.json` `source: "recorded"`, coverage dates, builder version and a hash of the raw inputs. Venue prices
  are converted to probabilities in [0, 1]. Timestamps are UTC.
- **Point-in-time care:**
  - Documents use the time they became public as `published_at`. When only a date is known, use the end of that
    day (conservative), and say so in the manifest.
  - Contract `resolved_at` is the venue's settlement time. Election-night information shows up in prices before
    that, which is fine: it's in the data the way it was in the world.
  - Text that may only be stored as summary + quoted span (licensing) is stored that way, with a hash of the
    original, and the source rule still works on the stored quote.
- **Data quality report** (`runs/data-quality/<dataset>.md`): gaps, stale quotes, outliers, cross-venue gaps over
  time, hours with low liquidity, missing bars, document counts per actor per week. Problems are fixed or
  documented, never silently smoothed.
- If only daily target bars are available, the canonical format already holds them. Make sure phase 4's alignment
  and attribution handle a daily frequency (config, not new code); add tests for daily if they don't exist.

## 7c. Frozen config, replay, evaluation

- **Freeze before running.** Before the first full replay on real data, commit the scenario, target list, trigger
  rules, budgets, aggregation method and every threshold, and tag the commit (`real-replay-v1`). Record it in
  `docs/decisions.md`. Tuning settings after seeing results and then reporting those results as if they were
  out of sample is not allowed; any later change is a new, separately reported run.
- Run `make replay` on the recorded dataset with the LLM orchestrator, budget-capped; also run it with
  `RuleOrchestrator` as a baseline.
- **Evaluation without ground truth** (`harness/eval/recorded.py`):
  - **Realized-outcome check:** after resolution, the realized outcome picks one row of the conditional matrix.
    Compare each target's realized abnormal return (factor-adjusted) over 1 and 5 trading days after the result
    became clear with the forecast's conditional mean and interval for that outcome. Report coverage across targets.
  - **Negative controls:** the no-exposure companies should end as "no detectable effect".
  - **Stability:** how often the forecast changed, and whether the changes followed probability moves or new
    evidence (from the changelog).
  - **Synthetic vs real comparison:** the same metrics side by side with the synthetic runs.
  - **Be honest about sample size:** one election is one draw. The write-up must say clearly what can and can't be
    concluded from it.
- Output: `runs/<run_id>/real-eval.md`, written for the final report.

## 7d. (Optional) Read-only live adapter — `harness/data/live/`

Only if there's time and a live market worth following. Implements the same `DataSource` interfaces against live
APIs, records everything it reads into the archive in the canonical format, and must pass the same contract tests
(phase 1) using recorded responses (no network in tests).

---

## Tests (no network, no real LLM)
- Downloaders tested against saved sample responses in `tests/fixtures/raw_samples/` (tiny and synthetic or clearly
  allowed to share; **no licensed content in git**).
- The builder turns sample raw data into a valid canonical dataset that passes the phase 1 contract tests.
- Point-in-time rules: date-only documents land at end of day; resolution is hidden before settlement.

## Out of scope for Phase 7
Trading, order placement, live ingestion beyond the optional 7d, sentiment-indicator work (phase 8).

## Acceptance checklist
- [x] `docs/data-sources.md` reviewed by the team, including licensing per source. _(7a: written for the provided
      data; the user filled the blocked-outlet and benchmark gaps. Licensing terms could not be re-checked offline:
      stated per source.)_
- [x] Firewall changes approved by the user and logged. _(N/A: the data was provided; no firewall change.)_
- [x] Raw data saved locally with `retrieved_at`; nothing licensed in git. _(Provided under `data/raw/`; retrieval
      dates in `docs/data-sources.md`; test fixtures are made up.)_
- [x] Contract mapping and target list (with negative controls) reviewed and committed before running.
      _(Signed off 2026-12-02: contracts as written; KO, PEP, PG, MCD as controls; primary set = 23 original
      thematic stocks; actors plus six national figures.)_
- [x] Canonical recorded dataset built; it passes the contract tests; data quality report written.
      _(`make build-real`; the builder's output on the raw samples runs the phase 1 contract tests; the real
      dataset passes schema validation and the point-in-time spot check; report in `runs/data-quality/`.)_
- [x] Config frozen and tagged before the first real replay. _(`real-replay-v1`, 2026-12-02: every setting written
      out; run plan, caps and evaluation rules in `docs/decisions.md` "7c freeze".)_
- [x] Real replay run with both orchestrators; `real-eval.md` written, including the sample-size caveat.
      _(LLM run stages A+B and the rule baseline, both at `real-replay-v1`; `scripts/eval_recorded.py` writes
      `real-eval.md` into both run folders. Result: every forecast null, nothing to score; see the summary.)_

## Phase 7 summary
_(7a–7c done, 2026-12-03; 7d, the optional live adapter, was not built.)_

**Built in 7c**
- The frozen config and tag `real-replay-v1`.
- `STOP_ON_BUDGET`: a replay stops at a run or day cap instead of degrading.
- `scripts/run_health.py`: a health check with no forecast values.
- `harness/eval/recorded.py` and `scripts/eval_recorded.py`.
- The runs: a plumbing slice, then LLM stages A and B, then a rule baseline, all finished with clean health checks.
  Run logs and the evaluation are in `docs/decisions.md`.

**Result (honest version)**
- The pipeline ran on real data end to end, with no look-ahead signal, no empty cell and no budget fallback.
- But it produced **no usable forecast**: all 47 targets are "no detectable effect" in both runs, so coverage could
  not be measured.
  - The market attributor had too few daily rows to run.
  - The analysts found no sourced claim tying control of Congress to most companies.
- On the first close after the result, the primary thematic stocks fell sharply against the factor model (10 of 23
  significant at 5%), so the null answer missed a large, if possibly coincident, sector move.
- The LLM orchestrator matched the rule baseline's answer at less than half the calls after the opening pass, with
  far fewer escalations.

**Deferred / known gaps**
- 7d (live adapter).
- Fixes for the gaps above. Each needs a new, separately reported run:
  - attribution on few daily rows;
  - a power or utility factor;
  - company-specific policy sources;
  - short claim ids that the gate could resolve.
- One election is one draw, so nothing here speaks to calibration.

### Status after 7a and 7b (2026-12-02; the phase summary follows after 7c)

**Built**
- `docs/data-sources.md`: the provided sources, with what each holds, lacks and may store.
- Dataset schema 1.1: the manifest gains `inputs_sha256` and `notes`.
- The scenario and its signed-off companion files: `scenarios/midterms_2026_real{,.contracts,.actors,.targets,.build}.yaml`.
- The generic builder `harness/data/recorded/`:
  - Kalshi trades → 1-minute quotes;
  - minute bars → daily bars at 16:00 New York;
  - Yahoo closes → daily factor returns;
  - team summaries → documents with code-only actor tags.
- The data quality report.
- `make build-real`.
- Daily-frequency tests for the phase 4 tool path.
- `data/recorded/midterms_2026_real_v1`, built locally: 8 contracts, 88,009 quotes, 3,055 bars, 512 factor rows,
  83 entities, 86 documents.

**Deviations from the spec (all in `docs/decisions.md`)**
- No survey, downloaders or firewall change: the data was provided.
- Bars are daily, because the factors are daily.
- Kalshi is the only venue: no governor market, no Polymarket.
- `opens_at` is a stand-in.
- Documents are summaries with no hash of the original.

**Known gaps (detail in the quality report)**
- Only about 11 trading days of driver data, so market attribution will very likely find nothing.
- The 24 manifest stocks marked "added" may postdate the election: primary results use the 23 original thematic stocks.
- The host session had seen post-election moves before the controls were chosen.

**For 7c**
- Freeze `event_estimation_bars` (≤ 45), `event_window_bars`, `factor_ids` (not `VOL`) and the trigger rules for
  1-minute quotes.
