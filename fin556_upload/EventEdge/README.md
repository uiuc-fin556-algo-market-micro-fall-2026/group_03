# EventEdge

Prediction markets vs. CME futures around market-moving events (UIUC FIN556 project).

Data are not in this repository (Kalshi trades/quotes, Databento CME bars, CME MBO order-book files). The fetch
scripts in `fetch/` and the configs show where each input comes from; paths in the configs are relative to the
parent folder of this repo.


Config-driven event backtest: prediction markets (Kalshi) x CME futures.
One codebase; everything event-specific lives in `configs/<event>.yaml`.

## Run

```bash
cd "3_fin556/event_backtest"
pip install polars pandas pyarrow scikit-learn lightgbm statsmodels matplotlib pyyaml tabulate
python run.py configs/midterms_2026.yaml            # ~45 s, writes results/midterms_2026/
python run.py configs/midterms_2026.yaml --perms 0  # skip permutation test, ~8 s
python run.py configs/stress_opens_2025.yaml        # Backtest B (order book), data already on disk
python run.py configs/election_2024.yaml            # event study + fixed splits, 2024 election
python run.py configs/elections_multi.yaml          # Backtest A v2: walk-forward + cross-event, 8 models (~1 h on 2 cores)
python run.py configs/strategies_2026.yaml          # trading strategies S1-S4, ~1 min
python run.py configs/event_rules.yaml              # S5 follow-then-fade, rolling over 17 events, ~2 min
python run.py configs/corr_atlas.yaml               # correlation atlas, ~30 s
python tests/test_validation.py                     # 16 validation checks
```

New data for another event: `fetch/fetch_kalshi.py` (any Kalshi events, public API) and `fetch/fetch_cme.py`
(Databento 1-minute bars; checks the cost first, stops above `--max-cost`).

**FOMC 2025-03-19 (Backtest B):** double-click `run_fomc.command`. It fetches ES for Mar 17-20 (16:00-20:10 UTC)
from the course Box with rclone, builds the per-second book features, and runs `configs/fomc_2025_03_19.yaml`.
Expect 1-2 hours for the fetch (each 10-minute Box file is ~1.5 GB streamed, ~10-30 MB of ES kept).

Data paths in the config are relative to `3_fin556/` (override with `--data-root`).

## Layout

| Path | What |
|---|---|
| `configs/midterms_2026.yaml` | Backtest A: Kalshi Senate/House/combo markets + ES, NQ, RTY, ZN, ZB, ZT (1-min) |
| `configs/election_2024.yaml` | 2024 election: Kalshi PRES/Senate/House/sweep + ES, NQ, RTY, ZN, ZB, ZT (Z4) |
| `configs/elections_multi.yaml` | Backtest A v2: both elections, 8 models, walk-forward + cross-event |
| `ebt/backtest_wf.py`, `ebt/multi.py` | Walk-forward / cross-event engine and its summary |
| `fetch/fetch_kalshi.py`, `fetch/fetch_cme.py` | Data pulls for new events |
| `configs/stress_opens_2025.yaml` | Backtest B: normal RTH opens vs the Apr 7 / Apr 10 2025 tariff-stress opens (data on disk) |
| `configs/fomc_2025_03_19.yaml` | Backtest B on FOMC 2025-03-19, same 16:00-20:15 UTC window on Mar 17-20 + Mar 27 control |
| `run_fomc.command` | One click: fetch FOMC-week ES from Box, build book features, run the FOMC backtest |
| `ebt/book_features.py` | Raw CME MDP3 (channel 310) -> one row per second: best bid/ask, depth L1/L5/L10, OFI, trades by aggressor, adds/cancels |
| `ebt/backtest_book.py` | Backtest B: train on normal days, test on a held-out normal day and on event days; liquidity study |
| `ebt/data.py` | Load Kalshi trades and CME bars, align on one UTC grid (`build_panel`). Halts stay NaN |
| `ebt/features.py` | Backward-looking features, forward-looking labels |
| `ebt/models.py` | Prior baseline, logistic regression, LightGBM, ridge (for R^2) |
| `ebt/backtest.py` | Train/test split with embargo, runs every model variant, permutation test |
| `ebt/metrics.py` | Hit rate, AUC, out-of-sample R^2, cost-adjusted P&L in ticks |
| `ebt/eventstudy.py` | Timeline plot, lead-lag correlation, pricing regression (Snowberg-Wolfers-Zitzewitz style) |
| `configs/corr_atlas.yaml`, `ebt/corr_atlas.py` | Correlation atlas: contemporaneous, lead-lag, vol regime, rolling, per event and regime |
| `tests/test_validation.py` | Validation checks (below) |

## What one prediction is

At every minute t the model answers: "will `target` go up or down over the next h minutes?" (h = 1, 5, 15).
Features use data up to the end of minute t only. The label is log(close[t+h] / close[t]).

Model variants (same rows for all):

| Variant | Purpose |
|---|---|
| baseline: always predict train up-share | zero-information reference, AUC = 0.5 by construction |
| logistic / LightGBM, CME only | what CME data alone can do |
| logistic / LightGBM, CME + Kalshi | does adding Kalshi help? |
| logistic, CME + Kalshi prob changes only | ablation: probability moves only |
| logistic, CME + Kalshi activity only | ablation: Kalshi trade counts only |

Splits (config `backtest.splits`):
- `pre_event_to_night`: train Nov 1 23:00 - Nov 3 22:00 UTC, test election night Nov 3 23:00 - Nov 4 05:00.
- `night_first_to_second_half`: train 23:00 - 02:00, test 02:00 - 05:00 UTC.
- 15-minute embargo between train and test so no training label overlaps the test window.

## Metrics

| Metric | Meaning | Reference |
|---|---|---|
| hit_rate | share of up/down calls that were right (zero-return bars skipped) | 0.50 = coin flip |
| auc | does a higher P(up) go with more ups? | 0.50 = no info, 1.0 = perfect |
| r2_oos | return variance explained out of sample vs predicting the train mean | <= 0 = useless |
| net_ticks | trade the signal every h minutes (no overlap), pay 1 tick per round trip | > 0 = profitable after costs |
| auc_perm_p | share of 200 shuffled-label refits whose AUC beats the real one | small = unlikely to be luck |

## Validation (all 16 pass)

1. Data sanity: UTC index, probabilities in [0, 1], Senate D and R legs agree (median gap < 2c), CME daily halt left as NaN.
2. Label alignment: label equals a hand-computed log return; labels crossing the halt are NaN.
3. No look-ahead: features computed on data cut off at t equal the full-data features at t (25 random t); a planted leaky feature is caught.
4. Embargo: the last training label ends before the first test row.
5. Synthetic signal: a planted Kalshi -> ES effect is found (AUC 0.64 with Kalshi vs 0.50 without).
6. Synthetic null: no planted effect gives AUC 0.5 +/- 0.04.
   Walk-forward: finds a planted Kalshi effect, stays at 0.5 on the null, never scores a row before its first refit;
   the clock features depend only on the config schedule (shuffling all market data leaves them unchanged).
Strategies: flat price -> every round trip costs exactly 1 tick + fee, entry one bar after the signal; on a random
walk a past-only rule loses about the cost while a future-peeking one wins (the test would catch look-ahead);
news-reaction entry happens exactly k bars after the news.
7. Book sanity: bid < ask after warm-up, depth L1 <= L5 <= L10, buy + sell = volume, corr(OFI, mid change) > 0.2.
8. Book no look-ahead: per-second book features computed on data cut off at t equal the full-data ones.
9. Correlation atlas: a planted lead or lag is found at the right lag and sign; contemporaneous intervals never overlap.

## First results (midterms 2026, v1: fixed splits, no clock control; superseded by v2 below)

See `results/midterms_2026/summary.md`. Short version:
- Election night: Senate-D probability 0.75 -> 0.99; ES -1.5%, NQ -2.8%, Treasuries rallied (`timeline_event_night.png`).
- Lead-lag: the strongest correlation for ES/NQ/RTY is at lag -1 (corr -0.16 to -0.18): CME moved about one minute **before** Kalshi.
- Pre-event -> night: Kalshi features do not help (avg AUC 0.51 vs 0.55 CME only). Expected: Kalshi barely moved before the night.
- Night first half -> second half: CME + Kalshi averages AUC 0.62 vs 0.55, permutation p <= 0.05 for ZN and ZT at every horizon (ZB at 1 and 15 min).
  **But** the ablation shows the gain comes from Kalshi trade counts, not probability changes (prob-changes-only averages 0.53).
  In the test window the probability was pinned near 0.99 (1-min change std 0.0008 vs 0.0063 in training), so trade counts are
  most likely acting as a clock (activity fading through the night), not as information. Treat as not established.
- P&L: at 1-minute horizons, 1 tick of cost wipes out every variant, especially in Treasuries.
- Small sample: about 150-180 test rows per run, one event. These numbers check the pipeline; they are not conclusions.

## Backtest A v2 (walk-forward, 2 elections, 8 models)

Data added: 2024 election (Kalshi PRES / CONTROLS / CONTROLH / POWER, 408k trades; CME Z4 contracts, $0.17),
Kalshi S&P 500 "at or above K" markets for 2026 (turned into an implied S&P level), DR/RD combo markets.
2022 and 2018: Kalshi had no election markets (CFTC); Polymarket 2022 markets exist but their trades are not
served by the API (AMM era, on-chain only); PredictIt has no intraday history. Not included.

Features (`ebt/features.py`, ~100-120 per target), in groups:
`cme` (own + cross returns, |returns|, realized vol 15/60, volume z, bar range, NQ-ES, rolling ES-ZN correlation),
`time` (minutes since polls closed, since the last scheduled marker / race call, markers passed),
`pm_dp` (probability change, surprise = change / sqrt(p(1-p)), level, uncertainty), `pm_act` (trade count,
contracts, taker-flow imbalance), `sp` (Kalshi-implied S&P change, gap to ES), `generic` (sign-free versions for
cross-event models). The `time` block is in every model, so Kalshi activity can no longer stand in for the clock.

Models (`ebt/models.py`): baseline, AR (own past returns), logistic, elastic net, random forest, LightGBM,
XGBoost, CatBoost, MLP. Same rows and features for all.

Training (`ebt/backtest_wf.py`):
- Walk-forward: start with the pre-event days + first hour of the night, refit every hour on every row whose
  label is already known, predict the next hour; expanding window to the end of the night (2026: ~5 h of test,
  ~290 rows per target and horizon; 2024: ~14.5 h, ~860 rows).
- Two labels: direction (up/down) and magnitude ("big move": |return| / (recent vol * sqrt(h)) above its training median).
- Cross-event: train on one election (whole window), test on the other's night; magnitude label, sign-free features.
- Kalshi gain = AUC(CME + time + Kalshi) - AUC(CME + time), 95% block-bootstrap interval (30-minute blocks).

Results (`results/elections_multi/summary.md`, `wf_direction_auc.png`, `wf_magnitude_auc.png`, `cross_event_auc.png`):

| | 2026 midterms | 2024 election |
|---|---|---|
| Walk-forward direction, mean AUC, CME + time / + Kalshi | 0.52 / 0.52 | 0.47 / 0.48 |
| Mean Kalshi gain (126 runs) | -0.007 | +0.011 |
| Runs with gain CI > 0 / < 0 (chance alone ~3 / ~3) | 3 / 13 | 14 / 4 |
| Walk-forward magnitude, mean Kalshi gain | -0.013 | -0.012 |
| Lead-lag peak (stocks) | CME leads by ~1 min | CME leads by ~10 min (weak, corr ~0.09) |

- 2026: with the clock controlled, Kalshi adds nothing. The v1 "AUC 0.62 from Kalshi activity" was the clock.
- 2024: a small, real-looking gain for linear models on bonds (ZN, ZB) and RTY at 15 minutes, driven by
  probability moves (not activity). But the models start from AUC below 0.5 (the overnight trend reversed what
  they learned before), so Kalshi moves them back to about 0.50-0.52: not a usable edge.
- Cross-event magnitude works: trained on 2024, the CME + time model ranks the 2026 night's big-move minutes with
  AUC 0.55-0.59 (all models; best 0.59 logistic / elastic net); 2026 -> 2024: 0.54-0.56. Volatility patterns
  around an election night transfer across events. Kalshi adds nothing on top (mean gain -0.006 / -0.015).
- Direction is event-specific: the outcome that won moved stocks up in 2024 (ES +2%, RTY +5.5% overnight, bonds down)
  and down in 2026 (ES -1.4%, bonds up). A cross-event direction model would need the sign of each outcome given
  in advance, so it is not run.
- P&L after 1 tick per round trip is noise around zero (sums of a few hundred ticks either way).
- Kalshi S&P markets traded only ~400 times on the 2026 night, so the implied S&P level is stale most minutes.

## Backtest A, trading strategies (parameters fixed before the event, tested on it)

    python run.py configs/strategies_2026.yaml        # ~1 minute; results/strategies_midterms_2026/

Rule: every parameter is chosen using only data available before the 2026 night, then frozen.
- S1, S2 (1-second, CME tick data with aggressor side): chosen on the 2026 pre-event days (Nov 1 23:00 - Nov 3 21:00 UTC).
- S3, S4 (1-minute, event-driven): chosen on the 2024 election night (the previous event).
- Selection score: t-statistic of mean net P&L per trade in the calibration window (min trades required).
- Tested on: `night_kalshi` (Nov 3 23:00 - Nov 4 05:00), `night_late` (to the Nov 4 cash open), `post_event` (Nov 4-6).
- Costs: at least 1 tick per round trip (buy at mid + half spread, sell at mid - half spread, half spread >= half tick)
  plus $2.5 per contract. Execution one bar after the signal.

| Strategy | Idea | Grid |
|---|---|---|
| S1 order-flow momentum | buyer- minus seller-initiated volume over N s, z-scored; cross theta -> follow or fade for H s | N, theta, H, follow/fade, vol gate: 288 per instrument |
| S2 pair mean reversion | NQ-ES and RTY-ES spread (beta from calibration), z over L s; enter at theta, exit at abs(z) < 0.5 | L, theta, Hmax, gate: 54 per pair |
| S3 scenario gap | online beta (futures move per unit of probability); trade when the futures lag beta * dp | W, kappa, H, min t: 54 per instrument |
| S4 news reaction | at poll closings, race calls and Kalshi jumps, follow or fade the first k minutes for H | k, c, H, mode, jump: 108, pooled over 6 instruments |
| Vol warning | logistic on sign-free CME + clock features, trained on 2024 + 2026 pre-event; gates S1/S2 | |

Out-of-sample results (USD per 1 contract; `summary.md` has the full tables, `*_grid.csv` every parameter set):

| | calibration | 2026 night (Kalshi hours) | rest of night | Nov 4-6 |
|---|---|---|---|---|
| S1 ES / NQ / RTY | +310 / +5,033 / +450 | +120 / -1,363 / -1,388 | -539 / +3,143 / -158 | -624 / -6,235 / -5,470 |
| S1 ZN | best set still -1,150: do not trade | | | |
| S2 NQ-ES / RTY-ES | -372 / +1,112 (t 3.7) | -2,872 / -373 | +366 / -521 | +147 / +759 |
| S3 ES / NQ (others: 0-6 trades) | +3,600 / +1,953 (2024) | +565 / -2,335 | | |
| S4 news reaction, all | +2,227, 34 trades (2024) | +6,590, 28 trades, t 3.2 | | |

What it says
- 1-second strategies (S1, S2) do not survive a 1-tick cost out of sample. Even in calibration only 0-21% of S1
  parameter sets make money; the chosen sets are the lucky tail. NQ order-flow momentum is the only one with some
  persistence (it made money in calibration and in the late night), and it gave it all back on the Nov 5 sell-off.
- RTY-ES reversion (t 3.7 in calibration) held up on Nov 4-6 (+$759, 92 trades) but lost on the night: relative-value
  rules break exactly when news hits one leg harder (small caps vs the index).
- S3 trades rarely in 2026 because CME moved before Kalshi (see lead-lag); a lagging signal cannot be front-run.
- S4 is the one that transferred: rules chosen on 2024 (follow the first 1-minute move after news, hold 5 minutes)
  made money on 2026, driven by ES / NQ / RTY (14 of 15 trades won); bonds roughly flat. Small sample: the
  median of all 108 parameter sets lost money on 2026, so this is a lead, not a proven rule.
- Reaction paths (`reaction_paths.png`): on the 2026 night stocks kept moving with the news for ~5 minutes and then
  reversed over 15-60 minutes (fade after 5 min, hold 30: median +$6.7k across the grid); in 2024 stocks faded sooner
  while bonds kept trending. The shape "short continuation, then reversal" is the most promising rule to test on
  more events.
- Vol warning works out of sample (AUC 0.58-0.65 on the night, 0.54-0.60 on Nov 4-6) and is the most reusable piece.
- Scenario pricing (`scenario_pricing_2026.csv`): beta ES ~ -250 bp, NQ ~ -520 bp per full move in P(Democrat Senate);
  at 23:00 UTC with p = 0.745 that implied ~ -65 bp still to come for ES if Democrats won; ES then fell ~150 bp in
  the next 4 hours, more than the beta implied, so the market priced more than the Senate outcome alone.

## S5 follow-then-fade, rolling across 17 events

    python fetch/fetch_cme_days.py ../../fomc_cme_databento 15:00-21:00 <FOMC dates>   # once; ~$0.13 in total
    python run.py configs/event_rules.yaml                                              # ~2 min

Events: 2024 election night, 15 FOMC days (Jan 2025 - Oct 2026; statement 14:00 ET and press conference 14:30 ET
as the two news times), 2026 midterm night. CME 1-minute bars (front month), ES NQ RTY ZN ZB ZT.

Rule per news time: watch the first k minutes; if the move is larger than c sigma, follow it for H1 minutes, then fade
it for H2 minutes (H1 = 0: pure fade; H2 = 0: pure follow). 180 parameter sets.
Rolling test: event i is traded with the parameter set that scored best on events 0..i-1 only (all past events, or
only past events of the same type).

| | events traded | net USD | events with profit |
|---|---|---|---|
| params from all past events | 14 | -15,248 | 3 |
| params from same-type past events | 13 | +3,634 | 4 |
| of which 2026 midterm (params from the 2024 election: follow 3 min, fade 10) | 1 | +20,361 (64 trades, 69% won) | 1 |
| of which FOMC | 12 | -16,727 | 3 |

Fixed rules with no fitting (same rule on every event): on FOMC days "follow the first minute for 5" made +$10.9k
(9 of 15 days positive) and "fade after 5 minutes for 30" +$14.5k (8 of 15): close to coin flips with a few big days.
"follow 5 then fade 20" made +$27.6k on elections (all from 2026) and lost $9.5k on FOMC.

What it says
- Election nights have a repeatable shape for stocks: they follow the news for ~5 minutes and give it back over the
  next 15-30 (`s5_reaction_paths_by_type.png`, both 2024 and 2026), while bonds keep trending. The heat map
  (`s5_shape_heatmap.png`) shows every "follow 3-5, fade 10-30" cell positive on elections.
- FOMC days do not share that shape: a jump in the first 1-2 minutes, then drift with no stable continuation or
  reversal at these horizons. Every follow-then-fade cell is negative on FOMC on average.
- So parameters must be learned per event type. Mixing types (all past events) chose FOMC-fitted rules that kept
  changing (parameters jump from event to event) and lost money.
- The election result rests on one out-of-sample election. More election-type events (primaries, 2022 via
  on-chain Polymarket data, foreign elections) would be needed before trusting it.

## Backtest B: order book (first run: stress opens)

Book features come straight from the raw captures, using the IE421 decoder (`2_ie421_processing/decoder_py`) and the
same MBP-10 book logic validated there. Output: `2_ie421_processing/data.nosync/book_features/ES_<date>.parquet`.

Design: every second, predict the direction of the ES mid over the next 1 s / 10 s (only seconds where it moved are scored).
Train on normal days (Mar 27, Mar 13, Apr 23 opens), then apply the same model to a held-out normal day (Feb 11 open,
`control`) and to the Apr 7 and Apr 10 opens (`event`, tariff stress). Features: spread, imbalance L1/L5/L10, microprice,
OFI over 1/5/10 s (scaled by depth), trade-flow imbalance, recent returns, realized vol, cancel/add ratio, activity, depth.

Results (`results/stress_opens_2025/summary.md`, `liquidity.png`, `book_auc_by_tau.png`):

| | control (Feb 11) | Apr 7 | Apr 10 |
|---|---|---|---|
| AUC, 1 s, all book features | 0.69 | 0.50 | 0.52 |
| AUC, 1 s, imbalance only | 0.72 | 0.52 | 0.52 |
| Hit rate, 1 s, imbalance only | 0.66 | 0.52 | 0.51 |
| AUC, 10 s, imbalance only | 0.58 | 0.51 | 0.51 |

- The book signal that works on an ordinary day (AUC ~0.7 one second ahead) is close to useless on the stress days,
  for the whole two hours (`book_auc_by_tau.png`).
- Liquidity on stress days vs normal days: L1 and L5 depth about 0.24x, spread 1.6x, cancels 1.7x, volume 1.7x,
  absolute mid move per second 3.1x, price impact of order flow 2.7x.
- Apr 7 shows a spike in volume and price impact around minute 42 (14:12 UTC), consistent in timing with that
  morning's false "90-day tariff pause" headline.
- After 1 tick per round trip every variant loses money: a statistically real 1-second signal is not a tradable one at this cost.
- Caveats: one control day, one hour long, and a quiet one (its depth is above the training days'), so the control
  number flatters the model; the training days' in-sample AUC is 0.58. More normal days are needed to separate
  "event stress" from "just a volatile day". The stress days have no exact event time; FOMC fixes that.

## Backtest B, second run: FOMC 2025-03-19 (exact event time)

    python run.py configs/fomc_2025_03_19.yaml      # results/fomc_2025_03_19/

Train on Mar 17-18 (16:00-20:15 UTC), apply unchanged to Mar 27 (control), Mar 19 (event, statement 18:00 UTC) and
Mar 20 (post). Fix on 2025-12-01: `pick_front_month` had chosen the ESH5-ESM5 calendar spread on Mar 17 (roll week,
the spread out-traded the outrights); it now only considers securities trading at an outright-like price, and Mar 17
was rebuilt on ESM5 (4916). Results below are after the fix.

| | control Mar 27 | event Mar 19 | post Mar 20 |
|---|---|---|---|
| AUC 1 s, logistic all features | 0.645 | 0.607 | 0.620 |
| AUC 10 s, logistic all features | 0.547 | 0.506 | 0.538 |

- Around the statement (`book_auc_by_tau.png`, 10-minute buckets): on Mar 19 the 1-second AUC is ~0.66 in the two
  hours before 18:00 and drops to ~0.53-0.58 for about 100 minutes after; the control day stays at ~0.65 all session.
- Liquidity on the event day vs normal days: L1 depth 0.86x, L5 0.80x, volume 1.46x, absolute mid move 1.32x,
  price impact 1.11x, spread unchanged. Much milder than the April 2025 tariff opens (depth ~0.24x).
- Every variant still loses after 1 tick per round trip.

## Correlation atlas (descriptive, correlation first)

    python run.py configs/corr_atlas.yaml      # ~30 s; results/corr_atlas/

Same measures for every event, on the 4-week data (2024: Oct 22 - Nov 20; 2026: Oct 20 - Nov 4 05:00, when the
Kalshi markets closed). Regimes: `pre` (window start -> first polls close), `event` (first polls close -> next cash
open in 2024, -> market close in 2026), `post` (2024 only). Code: `ebt/corr_atlas.py`.

- Contemporaneous: corr(probability change, futures log return) over the same NON-overlapping h-minute interval,
  h = 1, 5, 15, 30, 60, 120; Fisher 95% CI; beta = bp per +10 pp; share of intervals where the probability moved.
- Lead-lag: corr(dp(t), return(t + L)) on 1- and 5-minute changes (L < 0: CME first). Minute scale only, since Kalshi
  timestamps are server match times.
- Volatility regime: same correlation when ES 60-min realized vol (backward-looking) is above / below its 80th pct.
- Rolling: 15-minute changes over a rolling 4-hour window around t0 (noise band +/- 0.49 at 16 observations).
- Context: ES-ZN return correlation per regime.

Main signal, correlation with the futures return over the same interval:

| | h = 1 min | 5 | 15 | 30 | 60 |
|---|---|---|---|---|---|
| 2024 event night, P(Trump) vs ES / ZN | +0.01 / -0.03 | +0.05 / -0.12 | +0.22 / -0.23 | +0.34 / -0.62 | +0.59 / -0.80 |
| 2024 pre (2 weeks), vs ES / ZN | +0.01 / +0.00 | -0.02 / -0.02 | +0.02 / -0.04 | -0.01 / +0.02 | +0.17 / +0.04 |
| 2026 event night, P(D Senate) vs ES / ZN | -0.09 / +0.05 | -0.28 / +0.17 | -0.16 / +0.13 | (N = 11) | (N = 5) |
| 2026 pre (2 weeks), vs ES / ZN | +0.01 / +0.00 | -0.00 / -0.00 | +0.02 / +0.02 | -0.04 / +0.14 | -0.09 / +0.15 |

What it says
- The co-movement is a long-horizon phenomenon: at 1 minute it is ~0 even on election night; it grows with the
  interval and reaches |corr| 0.6-0.8 at 60 minutes in 2024 (`horizon_profile_*.png`). This is David's "zoom out":
  at short intervals the two markets are not synchronized (Kalshi lags, its last-trade price bounces), so 1-minute
  correlations understate the link.
- Lead-lag on the 2024 night: the clearest peak is ES / ZN about 10 minutes BEFORE Kalshi (5-minute changes:
  ES +0.21, ZN -0.23 at L = -10; noise band 0.15). 2026: peak at L = -1 minute (1-minute changes, ES -0.18). In
  neither event does Kalshi move first.
- Before the event the link is weak but has the same sign as on the night at 60-120 minutes (2024: ES +0.17 to +0.24
  with P(Trump); 2026: ZN +0.15, ES -0.09 with P(D Senate)): the market priced the outcomes the same way before the
  night, just with little news flow.
- The combination markets track rates more tightly than the single-chamber ones on the 2026 night (15 min:
  "R House, D Senate" vs ZN +0.57, ZB +0.61; Senate alone +0.13): the split outcomes are what mattered for bonds.
- Stocks and bonds decouple on election nights: ES-ZN correlation -0.42 (2024) and -0.75 (2026) at 15 minutes,
  vs ~0 in the two weeks around.
- After the 2024 election P(Trump) sits near 1 and its small moves carry little (|corr| <= 0.17).
- Caveats: event regimes are short (2026: 6 hours, N = 23 at 15 min), so CIs are wide.

### v2 (Dec 3): 2025 episodes, false-discovery control, p-method check

Added two of David's episodes as inline events (`spec:` in the config), with CL (crude) and GC (gold) added to the
futures. Feb 28 2025 (Trump-Zelensky) is not included: Kalshi had no Ukraine market until Mar 5 2025.

| Event | Main signal (Kalshi) | Other signals | Event regime |
|---|---|---|---|
| `tariffs_2025` | P(US recession starts in 2025) | P(Fed cut in May), P(cut > 25 bp in May), P(emergency FOMC meeting) | Apr 2 20:00 (announcement) -> Apr 10 00:00 (day after the 90-day pause), 118 h |
| `iran_2025` | P(new US-Iran nuclear deal in 2025) | P(US-Iran meeting before Jul 1), P(Fed cut in July), P(recession) | Jun 12 23:30 (Israeli strikes) -> Jun 25 00:00 (after the ceasefire), 180 h |

Changes to the method: Benjamini-Hochberg q-values within each event (`*` in the tables, q < 0.05); per-minute
probability also computed as the volume-weighted average of the minute's trades (`sensitivity_p_method.csv`);
prices are not carried past a market's last trade (`data.stop_after_last_trade`, atlas only); a cross-event table
(`cross_event.csv`).

| Event regime, main signal | ES 15 m | ES 60 m | ZN 60 m | shortest h with q < 0.05 (ES) | ES lead-lag peak |
|---|---|---|---|---|---|
| 2024 election, P(Trump) | +0.22 | +0.59 | -0.80 | none (ZN: 30 min) | CME first, ~10 min |
| 2026 midterms, P(D Senate) | -0.16 | n/a | n/a | none | 0 (5-min bars) |
| 2025 tariffs, P(recession) | -0.29 | -0.46 | -0.10 | 15 min | CME first, ~10 min |
| 2025 Iran, P(US-Iran deal) | +0.09 | +0.11 | -0.07 | none | none |

What it adds
- Tariffs is the clearest case so far: with 118 event hours, P(recession) moves against stocks and oil from 15
  minutes on (ES -0.29 at 15 min, -0.46 at 60, -0.58 at 120; CL -0.50 at 60) and with 2-year notes (ZT +0.36 at
  60 min: recession = lower short rates). P(Fed cut in May) shows the same pattern (ES -0.60 at 120 min). Gold
  rises with P(cut > 25 bp). None of it is visible at 1 minute; CME again moves first (~10 min on 5-minute bars).
- Iran: the Kalshi markets that existed (deal, meeting) barely co-move with futures (|corr| <= 0.12 up to 60 min;
  CL -0.31 at 120 min, not significant). Kalshi listed no "US strikes Iran" market, so the war risk itself was
  not priced there; Polymarket had such markets.
- False-discovery control matters: single election nights are too short for any ES cell to survive it.
- Volume-weighted vs last-trade probability changes little (election nights within +/- 0.1), so the low 1-minute
  correlation comes from timing (CME first), not from bid-ask bounce in the Kalshi price.

## Calibration of Kalshi prices (Dec 4)

    python run.py configs/calibration.yaml      # results/calibration/

Price = last trade at or before close - horizon (dropped if older than `max_age`), compared with the result.
Groups: every 2025 daily S&P 500 close-range market (KXINX, 219 settled days, 6,570 markets; 11-20% traded near each
horizon) and every FOMC decision market Jan 2025 - Oct 2026 (15 meetings x 5 outcomes). Code: `ebt/calibration.py`.

| Group, horizon | priced | Brier | reliability | resolution | calibration slope |
|---|---|---|---|---|---|
| S&P daily, 6 h before close | 1,129 | 0.119 | 0.001 | 0.012 | 0.99 |
| S&P daily, 3 h | 1,317 | 0.104 | 0.002 | 0.028 | 1.24 |
| S&P daily, 1 h | 908 | 0.132 | 0.002 | 0.046 | 0.93 |
| S&P daily, 15 min | 739 | 0.128 | 0.003 | 0.076 | 0.96 |
| FOMC, 30 days before | 73 | 0.039 | 0.008 | 0.133 | (unstable) |
| FOMC, 1 day before | 74 | 0.002 | 0.002 | 0.162 | (unstable) |

- S&P daily brackets are well calibrated (reliability <= 0.003, slope 0.93-1.24). A small favourite-longshot bias:
  cheap brackets pay out less than their price, significantly at 3 h (price 3c -> 0.7%, 9.5c -> 6.4%: -2.4c and
  -3.1c per $1 contract, event-bootstrap CI below zero); elsewhere within noise. Before fees and spread.
- FOMC outcomes were almost perfectly priced: a day before, every contract under 25c lost and every one above 75c won.
  15 meetings only, and the slope is meaningless with near-perfect separation.
- Caveat: only markets that traded near the horizon are priced, so untraded far-out brackets are missing.

## Risk of S4 / S5 and fee profiles (Dec 4)

    python run.py configs/strategies_2026.yaml --fee-profile retail_ibkr     # also: none, flat_2.5
    python run.py configs/event_rules.yaml     --fee-profile retail_ibkr
    python run.py configs/risk_s4_s5.yaml                                    # results/risk_s4_s5/

Fees are now per instrument and per side (`ebt/strat/engine.py`, `FEES_PER_SIDE`): `none`; `flat_2.5` (the old
$2.5 round trip); `retail_ibkr` = IBKR $0.85 + exchange fee + NFA $0.02 per side (ES/NQ/RTY $2.25, ZN $1.67,
ZB $1.74, ZT $1.52; IBKR fee pages, Dec 2026). Member rates are not filled in (not verified).

| Retail fees, 1 contract per trade | trades | net USD | win | t | worst trade | top-3 share | net without top 3 | max drawdown | max open | return on peak notional |
|---|---|---|---|---|---|---|---|---|---|---|
| S4, 2026 night | 28 | 6,549 | 64% | 3.2 | -66 | 51% | 3,210 | 91 | 6 | 0.43% |
| S5, 2026 midterms | 64 | 20,272 | 69% | 4.1 | -160 | 37% | 12,840 | 160 | 6 | 1.34% |
| S5, all 13 out-of-sample events | 267 | 3,250 | 46% | 0.24 | -3,885 | 294% | -6,316 | 28,902 | 12 | 0.10% |

- Fees barely matter at 1-minute frequency: retail vs no fees changes S4 by $110 and S5 (2026) by $249; the 1-tick
  spread cost dominates. They matter for the 1-second S1 / S2, which already lose.
- On the 2026 night both rules are clean (small worst trade, drawdown < $200) but half of S4 comes from 3 trades.
- Across all 13 out-of-sample S5 events the result is noise (t 0.24) with a $28.9k drawdown: FOMC days lose
  (-$11.2k on 2025-10-29, -$12.5k on 2026-07-29). The election result is one event.
- Notional, not margin: margin is broker-specific; peak notional is ~$1.5M for 6 open contracts (ES+NQ+RTY+ZN+ZB+ZT).

## Event impact (Dec 4)

    python run.py configs/impact.yaml          # results/impact/

News times = scheduled markers + Kalshi jumps (>= 5 points in 3 minutes), events of the correlation atlas. Per news
time: move after 1/5/15 min, final move (mean of minutes 51-60), half-time (first minute at half the final move),
settle time, share of the peak given back. Code: `ebt/impact.py`.

- Futures price scheduled news first: on 19 scheduled news times, ES / NQ / ZN reach half their move a median 2 minutes
  before Kalshi (63-68% of the time first); crude first by 5 minutes (4 news times).
- Price discovery takes most of the hour: median half-time 4-24 minutes, settle 36-51 minutes.
- Overshoot is common: on election and Iran news a median 21-55% of the peak futures move is given back within the hour.
- Tariff news moved futures most (median final ES 220 bp, CL 300 bp) with little give-back.

## Passive (limit-order) simulation (Dec 4)

    python run.py configs/fomc_2025_03_19.yaml --passive      # results/fomc_2025_03_19__passive/
    python run.py configs/stress_opens_2025.yaml --passive

1-lot limit orders join the back of the queue at the best bid / ask every 5 s, live 10 s; fills from per-second
traded volume against the queue ahead (conservative: trades only; optimistic: cancels also shorten the queue).
Scored by markout (mid h seconds after the fill vs our price, ticks). Rules: quote both sides; only the side the
logistic model favours; both unless the model leans. Code: `ebt/passive.py`.

| 60-s markout of fills, ticks (conservative) | quote both | signal side only |
|---|---|---|
| FOMC train days 3/17, 3/18 | -0.13, -0.31 | +0.01, +0.08 |
| FOMC control 3/27 | -0.31 | -0.59 |
| FOMC event 3/19 | -0.39 | -0.09 |
| Stress open 4/7 | -7.9 | -13.0 |

- Naive quoting at the back of the queue loses (adverse selection: we get filled when the price is about to move
  through us), worst by far on the 4/7 crash open.
- The signal helps on some days and hurts on others (control 3/27), so it has no stable value to a market maker in
  this simple setup. Front-of-queue position, faster cancels and order-level (not per-second) replay would be the
  next steps.

## More control days, Feb 28 event, sentinel orders (Dec 4)

ES days added from the iCloud archive (`Market Data Archive/cme_glbx/<day>/ES.HH00.slim.zst`, already channel 310):
2/5, 2/20, 2/26 (normal) and 2/28. `ebt/backtest_book.available_days` skips days whose features are not built yet
(3/25 and 3/26 are configured as FOMC / stress controls but still cloud-only).

- Stress opens with 4 normal controls instead of 1: control 1-second AUC 0.60-0.72 (2/11 was the best of them),
  stress days 0.50-0.52. Liquidity vs normal: L1 depth 0.19x, spread 1.6x, cancels 1.7x, price impact 3.2x.
  The conclusion holds and is more robust; the single control day had flattered the "normal" level.
- Feb 28 2025, Trump-Zelensky (`configs/zelensky_2025_02_28.yaml`, t0 = 17:10 UTC from the White House pool reports,
  approximate): 1-second AUC 0.61 vs 0.75 on the control day; L1 depth 0.43x, impact 1.75x. The signal is weak all
  day, not only after the meeting (by 10-minute bucket 0.56-0.67 on the event day vs 0.64-0.90 on the control).

Sentinel orders (`configs/sentinel.yaml`, `ebt/sentinel.py`; MBO tables from `decoder_py/to_parquet.py`): in trades
that filled >= 3 resting orders at one price, the resting order filled first (front of the FIFO queue) vs later ones.
Windows: 3/18 and 3/19 18:00-20:00, 3/27 and 4/7 opens, 2/28 16:00-18:00 UTC (0.19-0.78 M resting fills each).

| | share of 1-lots, all adds | rank 1 (front) | rank 2 | rank 3-5 | rank 1, sweeps >= 10 lots |
|---|---|---|---|---|---|
| 3/18 normal | 0.86 | 0.67 | 0.81 | 0.80 | 0.54 |
| 3/19 FOMC | 0.83 | 0.70 | 0.85 | 0.82 | 0.53 |
| 3/27 normal open | 0.76 | 0.73 | 0.88 | 0.83 | 0.60 |
| 4/7 stress open | 0.89 | 0.86 | 0.93 | 0.89 | 0.55 |
| 2/28 Zelensky | 0.81 | 0.84 | 0.94 | 0.90 | 0.70 |

- No footprint of 1-lot sentinels at the front of the queue: front orders are LESS often 1-lots than the orders behind
  them, more so in big sweeps (0.53-0.70 are 1-lots), and they are not older (median age 0.1-0.3 s; 1-lots at the
  front are no older than 1-lots elsewhere).
- 76-89% of all ES order adds are 1-lots and a new 1-lot appears on the same side within 1 ms after ~70% of fills,
  whatever was filled, so a sentinel would be indistinguishable from ordinary flow in public data.
- The defining advantage (the private fill report arriving before the public trade) cannot be observed in the public
  feed. A sharper test would rebuild every level's queue order by order and follow orders that stay at the front
  through many trades.

## Strategy search: can any of this be traded? (Dec 5)

Three candidate strategies, each with parameters fixed on earlier data and tested on later or different data.
Short answer: none is a profitable, deliverable strategy after realistic execution. What survives is a risk tool
(the liquidity switch) and an election-night rule with too few events to trust.

### Strategy 1: Kalshi daily S&P 500 ranges vs a fair value from ES

    python fetch/fetch_kalshi_quotes.py ../calibration_kalshi/sp500_daily_2025   # Kalshi 1-min bid/ask (resumable)
    python run.py configs/kalshi_fv.yaml          # v1: last trade as the price
    python run.py configs/kalshi_fv_quotes.yaml   # v2: taker at real bid/ask, every listed market
    python run.py configs/kalshi_fv_maker.yaml    # v3: resting quotes around the fair value, fills from the tape

Fair value of each range market = P(S&P close in range) under a Student-t around ES now minus yesterday's basis, vol
from the last 120 minutes of ES. Code `ebt/strat/kalshi_fv.py`. Train Jan-Jun 2025 (k, theta), test Jul-Dec.

- The ES fair value IS a better forecast than the Kalshi quote mid (test log loss 0.064 vs 0.077, Brier 0.0197 vs
  0.0206, 34,627 snapshots), consistent with CME leading Kalshi in the atlas and impact studies.
- But it is not tradable. Test months, $ per contract:

| version | trades | P&L / contract | t |
|---|---|---|---|
| v1 last trade, 1c spread (look-ahead fixed) | 208 | +0.063 | 1.9 |
| v1 filled at the next actual trade | | -0.043 | -1.2 |
| v2 taker at real bid/ask (theta 0.10) | 178 | -0.017 | -0.5 (95% CI -0.09 to +0.05) |
| v2 no fee | 178 | -0.002 | -0.05 |
| v3 maker around fair value (theta 0.05) | 416 | -0.041 | -1.9 (95% CI -0.076 to -0.010) |
| v3 control: same quotes around the Kalshi mid | 408 | -0.065 | -3.0 |
| fade longshots at the bid | 191 | -0.016 | -1.1 |

- The v1 edge came from using the last trade as a price: real asks are ~1.5c wide on each side, which is about what
  the fair value is worth. As a maker the ES information is worth ~2.3c per fill (v3 vs its mid control), but
  adverse selection on Kalshi costs more than that.

### Strategy 2: ES market making with the book model and a liquidity switch

    python run.py configs/stress_opens_2025.yaml --passive     # also fomc_2025_03_19, zelensky_2025_02_28

Net ticks after 0.18-tick fees, 1-lot quotes, conservative queue, summed per role (all 9 extra control days included):

| config / role | quote both | both + switch | signal side | signal side + switch |
|---|---|---|---|---|
| stress opens, 4 normal controls | -2,416 | -2,350 | -2 | -23 |
| stress opens, events 4/7 + 4/10 | -21,051 | -81 | -7,054 | -135 |
| Zelensky 2/28, event | -4,069 | -255 | -1,043 | -218 |
| Zelensky, control 2/5 | -2,098 | -1,658 | -659 | -696 |
| FOMC 3/19, event | -2,814 | -841 | -405 | -112 |
| FOMC, control 3/27 | -2,395 | -1,897 | -1,190 | -682 |

- The switch (quote only when L1 depth >= the training 25th percentile and 60-s vol <= the 75th) removes 70-99% of
  event-day losses; on 4/7 it is off the whole window.
- Nothing makes money on normal days: back-of-queue 1-lot quoting from public per-second data is adversely selected.
  The signal-side rule is about break-even on the stress controls (+246, -40, +124, -332 by day) and loses elsewhere.
- Deliverable from B: a risk switch for an existing market maker, not a stand-alone strategy.

### Strategy 3: do the election news rules transfer to other news?

    python run.py configs/transfer.yaml       # ebt/strat/transfer.py, results/transfer/

S4 and S5 with their 2024-chosen parameters, no refitting, on the news times of the 2025 atlas episodes (retail fees):

| rule | 2024 election (in-sample) | 2026 midterms | tariffs 2025 | Iran 2025 |
|---|---|---|---|---|
| S4 news reaction | +$2,182 (t 1.8) | +$6,549 (t 3.2) | -$37,259 (t -2.7) | -$7,834 (t -4.7) |
| S5 follow-then-fade | +$4,734 (t 2.5) | +$20,272 (t 4.1) | +$7,035 (t 0.4) | -$1,738 (t -0.8) |

- Both rules worked on two election nights and fail on tariff and geopolitical news (S4 loses heavily on tariff days,
  where futures kept going after the first minute instead of reverting). Combined with the 13-event S5 roll (t 0.24),
  the rules are election-night specific: 2 positive events is not enough evidence to trade them.

### What the project can honestly deliver

- Descriptive results that hold up: CME leads Kalshi by 1-10 minutes; co-movement only appears at 15-60 minute
  horizons; Kalshi is well calibrated with a longshot bias; the ES order book becomes unpredictable on stress days
  (AUC 0.50-0.52 vs 0.60-0.72) and is weak all day around political news.
- A forecast improvement (ES fair value beats Kalshi on S&P ranges) that is real but smaller than Kalshi's spread.
- A risk switch that cuts market-making losses on event days by 70-99%.
- Most promising next step: the S&P range fair value as a MAKER with smarter quoting (only quote when the fair value
  sits outside the spread, cancel when ES moves), tested on order-level Kalshi book data rather than 1-minute candles.

## Next

- Add Kalshi S&P 500 range / above-below markets as signals (direct price forecasts, comparable to ES).
- Add AP race-call times to `event.markers`.
- Replace trade-count features with a de-trended version, or add a time-of-night control, to test the activity effect properly.
