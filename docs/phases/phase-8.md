# Phase 8 — Resolution scoring and the sentiment indicator (stretch)

Goal: use the archive (`docs/design.md` §11, §13). When a contract resolves, every forecast version from the time
is scored automatically, and calibration feeds back into the orchestrator. In parallel, the attribution module
produces the two sentiment-indicator series: lead-lag results and the bias gap.

Needs phase 7 (recorded data) for anything meaningful; the code can be built and tested on synthetic data.

Sessions: **8a** archive tiers → **8b** resolution scoring + calibration feedback → **8c** lead-lag →
**8d** bias decomposition + gap series.

---

## 8a. Archive tiers — `harness/store/archive.py`

- **Hot:** the live store, as now.
- **Warm:** when a scenario is resolved, pack its full version chains, evidence, events and run manifests into a
  compressed bundle (Parquet + zstd, plus a manifest with schema versions and hashes) under `data/archive/`.
  `load_bundle()` restores it into a store for replay.
- **Cold:** large raw content kept as hash + summary + quoted spans, with full text only where the source's license
  allows (from `docs/data-sources.md`).
- Every record keeps its `schema_version`; loading a bundle with an older version goes through tested migrations.

## 8b. Resolution scoring and calibration — `harness/eval/resolution.py`

- A `resolution` event triggers scoring automatically: pull every forecast version made before the resolution and
  score it.
- Our forecasts are effects, not probabilities, so the scores are:
  - interval coverage of the realized (factor-adjusted) move, at the 50/80/95% levels;
  - a Brier score on derived probabilities, such as P(effect > 0) for each target, against what happened;
  - error of the conditional mean for the realized outcome.
- Logged by role type, scenario category and horizon.
- **Calibration feedback:** the orchestrator receives a per-role calibration summary in its context, and the
  aggregator can down-weight a role type whose intervals are badly calibrated (config flag, off by default; turning
  it on is a logged decision).

## 8c. Lead-lag (expectation indicator) — `harness/quant/leadlag.py`

- For each driver × target: cross-correlations of Δp and factor-adjusted returns at a range of lags, and a
  Granger-style test, with HAC standard errors and a correction for testing many pairs.
- Output: the lead time (if any) of each driver over each target, with confidence; stored as an indicator series.

## 8d. Bias decomposition and gap series (sentiment indicator) — `harness/quant/bias.py`

- **The "rational probability" benchmark** (open question 7) must be chosen and written down before any results are
  looked at. Options to compare in a short doc: a favourite–longshot correction curve fitted on resolved contracts
  (the low-price bias noted in design §13), a cross-venue consensus, or a simple model-based estimate. ASSUMPTION
  until the team decides.
- Gap series = market probability − benchmark, for each driver over time. **Once defined, the definition is frozen
  and versioned**, and the series is archived from then on (design §11, use 4).
- Lead-lag tests of the gap series against a traditional sentiment measure available in the price data (for
  example a volatility index).

## Tests
- Archive round trip: pack → load → identical store; migrations tested.
- Resolution scoring on synthetic runs, where the right scores can be computed from truth.
- Lead-lag recovers a planted lead on simulated series and finds none on independent series (false-positive rate
  near nominal).
- The gap series is reproducible from its frozen definition.

## Acceptance checklist
- [ ] Warm archive bundles with round-trip tests.
- [ ] Resolution events trigger scoring automatically; results per role and category.
- [ ] Calibration feedback available behind a flag.
- [ ] Lead-lag and gap series computed, frozen, archived and written up (with honest caveats about sample size).

## Phase 8 summary
_(Claude Code fills this in when the phase is done.)_
