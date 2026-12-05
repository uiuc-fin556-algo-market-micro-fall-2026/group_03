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
      _Later versions (after v1, reported separately): v2.1, v2.2 and v3 (final), each evaluated beside the earlier
      ones in its own `real-eval.md`; see the summary.)_

## Phase 7 summary
_(7a–7c done, 2026-12-05. v3 is the final run; no more runs. 7d, the optional live adapter, was not built.
Run logs, decisions and per-target numbers: `docs/decisions.md` and each run's `real-eval.md`.)_

### 1. What the system is
An automated pipeline that **replays** the 2026 US midterms hour by hour on real recorded data, as if live. At each
simulated hour it sees only what existed at that hour. It produces a numeric **1-day forecast** for each of 47
stocks: the expected abnormal return on the first trading day after the result is clear, with 80% and 95%
intervals.

- **Inputs:**
  - Kalshi market odds, from 603k state-race trades plus the House and Senate markets;
  - time-stamped, fact-checked news and policy summaries (197 documents);
  - daily stock prices and factor returns.
- **Drivers** (the outcomes a forecast is conditioned on):
  - control of the House and of the Senate;
  - 10 key governor races: TX, OH, GA, PA, AZ, NV, IA, WI, MI, FL.
- **Governor scope:** a governor driver applies only to the stocks with real operations of the right kind in that
  state (18 stock–state pairs, reviewed by the user). Every other stock gets no term for it.
- **Evidence only:** the other governor races, the state legislatures and local data-center ballot measures. The AI
  can read their odds and news but they are not drivers.
- **Who does what:** AI agents find sourced claims, reason about each company's exposure, and review each other's
  estimates. Plain code does the routing, the clock, the market math, and the combining of estimates and odds into
  each forecast.

### 2. Run history
v1 was set up and frozen before any result was seen. **Every later version is a change made after v1,** designed
by people who had already seen v1's result and the realized stock moves. Each version is reported separately; none
replaces v1.

Scores: 1 trading day, the 23 primary stocks (the original thematic names), forecasts conditioned on the realized
outcome. "Zero" is the mean absolute error of forecasting no move for every stock: 0.061.

| Version | What changed, and why | Read at | LLM calls | Tokens | Number / null / pending | Sign right | Mean abs. error (zero: 0.061) | 80% coverage | 95% coverage | Controls passed |
|---|---|---|---|---|---|---|---|---|---|---|
| **v1** (frozen) | — | the clear time (Nov 4 01:16Z) | 1,160 | 12.0M | 0 / 47 / 0 | – | – | – | – | 4/4 (trivially: everything null) |
| **v2.1** (after v1) | See the list below. | Oct 20 01:00Z: the opening pass only | 724 | 12.0M | 47 / 0 / 0 | 14/23 | 0.063 | 19/23 | 21/23 | 0/4 |
| **v2.2** (after v1) | See the list below. | Nov 3 00:00Z | 1,289 | 23.0M | 47 / 0 / 0 | 17/23 | 0.061 | 15/23 | 20/23 | 0/4 |
| **v3** (after v1, final) | See the list below. | Nov 3 20:00Z | 1,411 | 29.7M | 47 / 0 / 0 | 14/23 | 0.060 | 16/23 | 21/23 | 0/4 |

All 47 stocks (zero: 0.048):

| Version | Sign right | Mean abs. error | 80% coverage | 95% coverage |
|---|---|---|---|---|
| v2.1 | 25/47 | 0.053 | 41/47 | 44/47 |
| v2.2 | 31/47 | 0.049 | 34/47 | 43/47 |
| v3 | 25/47 | 0.049 | 36/47 | 44/47 |

**Why each version was made:**
- **v1** answered "no detectable effect" for all 47 stocks, so there was nothing to score. It had three causes:
  - only 9 daily rows of market data;
  - no source tying control of Congress to a company;
  - the reviewer escalated the only two numbers proposed.

  A rule-only baseline gave the same all-null answer, using more than twice the calls after the opening pass.
- **v2** gave the AI more to work with: two months more market history, policy summaries, and the right to combine a
  sourced policy claim with a labelled company-exposure fact (at a wider interval). It also ran the market check
  once at the start.
  - Its first day still had **0 of 47** numbers, so the user stopped it at 880 calls / 10.0M tokens. It has no row
    above.
- **v2.1:** the user asked that every stock end with a number.
  - Market evidence that did not pass the significance test is blended with a wide neutral prior.
  - Analysts commit to wide directional views instead of abstaining.
  - Every document before the start is read.
  - It used up its day's token cap in the opening pass, so only that state exists. It was accepted as v2.1's result.
- **v2.2:** most of v2.1's budget had gone to 174 refused retries over an interval that was too narrow. v2.2 widens
  such an interval to the minimum instead of refusing it, and raises the day cap so a full run fits.
- **v3:** added the state races. The 10 key governors became drivers scoped to the exposed stocks, and the other
  races, legislatures and ballot measures became evidence. It ran to 20:00Z on election day.

### 3. The honest finding
**No version beats forecasting zero on the 1-day move.**
- **Error:** on the primary 23, the mean absolute errors (0.060–0.063) all sit at the zero forecast's 0.061.
  v3's 0.0598 against 0.0606 is a 1% difference, not a meaningful one. On all 47, every version is worse than zero.
- **Coverage:** where it looks good, it comes from wide intervals, not accurate centres.
- **The market moved, and the system did not foresee it.** On the first close after the result, the power, grid
  and data-center names sold off. 10 of the 23 primary stocks had a significant abnormal return, averaging −4.5%,
  and the move had reversed within 5 days.
  - This selloff could not be predicted from the candidates' stated positions. Most of each version's 80% misses
    are these names.
- **The sign differences are not skill.** v2.2 has 17/23 right and v3 has 14/23, but this is mostly run-to-run
  variation of the AI.
  - On all 47, v3 lost 6 signs relative to v2.2 and gained none. 5 of the 6 are stocks with no governor term
    (ETN, KLAC, LRCX, NBIS, PWR); only NEE has one.
  - So the change does not come from the new drivers. No version's sign score should be read as skill.
- **Sample size:** one election is one draw. The stocks moved together on one day, so the 47 results are far from
  47 independent tests. Nothing here measures calibration.

### 4. What the governor drivers did
- **The reasoning:** the AI reasoned from a candidate's stance to a company's exposure in that state. 37 of the 43
  governor estimates cite a data-center moratorium.
  - Example: the Democratic candidate in Texas opposed the data-center electricity tax break and floated a temporary
    moratorium. A Democratic win therefore lowers the forecast for data-center and power names with Texas
    operations.
- **The realized outcomes:** Democrats won 9 of the 10 key governor races, and Florida went Republican. These
  results were read only by the scoring code.
- **Direction:** on all 8 stocks with a governor term, the governor terms lowered the forecast. The direction was
  right for 5 of 8 (CEG, CRWV, IRM, ORCL, VST) and wrong for DLR, EQIX and NEE.
  - On those 8, the governor terms were about as large as the House/Senate terms: mean absolute size 0.015 against
    0.010.
  - Dropping them would have lowered the error on the 8 a little, from 0.056 to 0.053.
- **The odds barely moved the forecasts.** From Oct 20 to the end of the run, the average forecast changed by
  0.0014, against an average forecast size of 0.009.
  - Of that change, the House/Senate odds gave 0.0014, the governor odds 0.0004 and new research 0.0012. These are
    mean absolute parts, so they do not add up to the total.
  - So **most of each forecast was set in the opening pass.** That fits the campaign: the candidates' stances did
    not change in the last two weeks.

### 5. Safeguards against look-ahead and leaks
- **Time-gating:** every data read takes the simulated time and never returns anything stamped later: quotes, bars,
  documents or results. The tests enforce this.
- **No post-election documents:**
  - v3 stopped at 20:00Z on election day, before any polls closed. The 30 documents in the dataset stamped after
    that were never visible.
  - v2.1 and v2.2 stopped earlier still. v1's scored state is at the clear time and contains no document from after
    the polls closed.
- **Sealed results:** the state-race results were delivered separately in `data/eval_only/`. Only the scoring code
  reads them, through one module (`harness/eval/eval_only.py`). A test checks that no agent, tool, replay or build
  config can reach them.
- **Close times hidden:** a market closes early once its race is called, so its close time hints at the result. No
  agent prompt or tool output shows a close time, and a test checks this.
- **Fact-checked news:** the summaries and their timestamps were checked by the team. The build stops if any
  document is stamped earlier than the time the team recorded for it.
- **Frozen configs:** each version was frozen and git-tagged before its run (`real-replay-v1` … `real-replay-v3`),
  and its scoring rules were fixed before any result.
- **Controls reported with their numbers:** the four negative controls (KO, MCD, PEP, PG) are shown with their
  actual forecasts, not just pass/fail. From v2.1 on, they fail.

### 6. Limitations and future work
- **The 1-day horizon is very noisy.** One sector-wide day dominates the result, and the frozen factor model has no
  power or utility factor.
- **The controls get numbers.** Since v2.1 every stock must end with a number, so the no-exposure controls receive
  small, unlabelled forecasts and fail. A better rule would let a weak estimate stay "no detectable effect".
- **One run per version.** The v2.2 vs v3 sign gap shows that the AI's run-to-run variance is comparable to the
  differences between versions. Repeat runs of one version would measure that variance.
- **The governor exposure list** (which stock is exposed in which state) was written from the model's background
  knowledge before the run, then reviewed by the user. It is not sourced company data.
- **Designed after seeing v1:** v2 onward were designed by people who had seen v1's realized moves. The changes were
  kept sector-neutral, and the factors and scoring rules were left unchanged.
- **Real-time use** would need live data adapters (7d, not built). The pipeline only replays recorded data.

### Built in 7c
- The frozen configs and tags `real-replay-v1`, `-v2`, `-v2.1`, `-v2.2` and `-v3`.
- `STOP_ON_BUDGET`.
- `scripts/run_health.py`: a health check that prints no forecasts.
- `harness/eval/recorded.py` and `scripts/eval_recorded.py`. Their options:
  - two or more runs side by side;
  - reading a run at an accepted earlier state;
  - the research vs odds change split;
  - sealed results and the split by driver group.
- Driver scopes (`driver_scopes`) and evidence-only contracts (`evidence_contracts`).
- `make app RUN=<run_id>` opens the web app on a given run.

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
