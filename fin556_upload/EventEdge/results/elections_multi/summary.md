# Backtest A v2: walk-forward + cross-event

Walk-forward: expanding window, refit every hour on all rows whose labels are known, predict the next hour.
`gain` = AUC(CME + time + Kalshi) - AUC(CME + time), same model and rows. `gain_ci_above_0` = runs whose 95% block-bootstrap interval is entirely above 0 (Kalshi helped beyond doubt); `below_0` = clearly hurt.
The `time` block (minutes since polls closed, since the last race call, calls so far) is in BOTH sets, so a Kalshi gain cannot come from Kalshi activity standing in for the clock.

## Walk-forward, direction: by event and model

| event         | model            |   runs |   auc_base |   auc_kalshi |   gain |   gain_ci_above_0 |   gain_ci_below_0 |
|:--------------|:-----------------|-------:|-----------:|-------------:|-------:|------------------:|------------------:|
| election_2024 | CatBoost         |     18 |      0.473 |        0.48  |  0.007 |                 0 |                 1 |
| election_2024 | LightGBM         |     54 |      0.471 |        0.471 |  0.001 |                 3 |                 0 |
| election_2024 | XGBoost          |     18 |      0.472 |        0.471 | -0.001 |                 0 |                 0 |
| election_2024 | elastic net      |     18 |      0.473 |        0.511 |  0.038 |                 4 |                 0 |
| election_2024 | logistic         |     72 |      0.485 |        0.52  |  0.047 |                28 |                 0 |
| election_2024 | neural net (MLP) |     18 |      0.488 |        0.481 | -0.007 |                 2 |                 1 |
| election_2024 | random forest    |     18 |      0.468 |        0.462 | -0.007 |                 0 |                 2 |
| midterms_2026 | CatBoost         |     18 |      0.517 |        0.5   | -0.017 |                 0 |                 2 |
| midterms_2026 | LightGBM         |     54 |      0.519 |        0.524 |  0.002 |                 3 |                 3 |
| midterms_2026 | XGBoost          |     18 |      0.519 |        0.524 |  0.005 |                 0 |                 0 |
| midterms_2026 | elastic net      |     18 |      0.542 |        0.538 | -0.004 |                 1 |                 3 |
| midterms_2026 | logistic         |     72 |      0.521 |        0.525 | -0.021 |                 0 |                16 |
| midterms_2026 | neural net (MLP) |     18 |      0.524 |        0.508 | -0.016 |                 1 |                 2 |
| midterms_2026 | random forest    |     18 |      0.515 |        0.516 |  0.001 |                 0 |                 1 |

## Walk-forward, direction: by event and target

| event         | target   |   runs |   auc_base |   auc_kalshi |   gain |   gain_ci_above_0 |   gain_ci_below_0 |
|:--------------|:---------|-------:|-----------:|-------------:|-------:|------------------:|------------------:|
| election_2024 | ES       |     36 |      0.464 |        0.462 |  0.002 |                 4 |                 1 |
| election_2024 | NQ       |     36 |      0.49  |        0.491 | -0.004 |                 0 |                 1 |
| election_2024 | RTY      |     36 |      0.455 |        0.466 |  0.022 |                 9 |                 2 |
| election_2024 | ZB       |     36 |      0.465 |        0.494 |  0.035 |                 9 |                 0 |
| election_2024 | ZN       |     36 |      0.482 |        0.507 |  0.032 |                 5 |                 0 |
| election_2024 | ZT       |     36 |      0.508 |        0.529 |  0.024 |                10 |                 0 |
| midterms_2026 | ES       |     36 |      0.471 |        0.468 | -0.007 |                 0 |                 1 |
| midterms_2026 | NQ       |     36 |      0.497 |        0.485 | -0.017 |                 0 |                 6 |
| midterms_2026 | RTY      |     36 |      0.509 |        0.541 |  0.024 |                 2 |                 0 |
| midterms_2026 | ZB       |     36 |      0.565 |        0.561 | -0.02  |                 0 |                 9 |
| midterms_2026 | ZN       |     36 |      0.555 |        0.554 | -0.008 |                 3 |                 6 |
| midterms_2026 | ZT       |     36 |      0.535 |        0.521 | -0.026 |                 0 |                 5 |

## Walk-forward, direction: other feature sets (mean AUC)

| event         | features                       |   auc |
|:--------------|:-------------------------------|------:|
| election_2024 | AR (own past returns)          | 0.475 |
| election_2024 | CME + time + Kalshi activity   | 0.473 |
| election_2024 | CME + time + Kalshi prob moves | 0.496 |
| midterms_2026 | AR (own past returns)          | 0.5   |
| midterms_2026 | CME + time + Kalshi activity   | 0.536 |
| midterms_2026 | CME + time + Kalshi prob moves | 0.501 |

## Walk-forward, magnitude: by event and model

| event         | model            |   runs |   auc_base |   auc_kalshi |   gain |   gain_ci_above_0 |   gain_ci_below_0 |
|:--------------|:-----------------|-------:|-----------:|-------------:|-------:|------------------:|------------------:|
| election_2024 | CatBoost         |     18 |      0.505 |        0.502 | -0.003 |                 0 |                 1 |
| election_2024 | LightGBM         |     54 |      0.516 |        0.517 |  0.003 |                 0 |                 0 |
| election_2024 | XGBoost          |     18 |      0.515 |        0.512 | -0.003 |                 0 |                 1 |
| election_2024 | elastic net      |     18 |      0.528 |        0.507 | -0.021 |                 0 |                 4 |
| election_2024 | logistic         |     72 |      0.515 |        0.502 | -0.028 |                 0 |                16 |
| election_2024 | neural net (MLP) |     18 |      0.523 |        0.5   | -0.023 |                 0 |                 1 |
| election_2024 | random forest    |     18 |      0.503 |        0.496 | -0.006 |                 1 |                 2 |
| midterms_2026 | CatBoost         |     18 |      0.519 |        0.498 | -0.021 |                 0 |                 1 |
| midterms_2026 | LightGBM         |     54 |      0.532 |        0.521 | -0.015 |                 0 |                 0 |
| midterms_2026 | XGBoost          |     18 |      0.535 |        0.513 | -0.023 |                 0 |                 0 |
| midterms_2026 | elastic net      |     18 |      0.454 |        0.467 |  0.014 |                 0 |                 1 |
| midterms_2026 | logistic         |     72 |      0.475 |        0.471 |  0.005 |                 0 |                 8 |
| midterms_2026 | neural net (MLP) |     18 |      0.472 |        0.454 | -0.018 |                 0 |                 1 |
| midterms_2026 | random forest    |     18 |      0.512 |        0.481 | -0.031 |                 0 |                 2 |

## Walk-forward, magnitude: by event and target

| event         | target   |   runs |   auc_base |   auc_kalshi |   gain |   gain_ci_above_0 |   gain_ci_below_0 |
|:--------------|:---------|-------:|-----------:|-------------:|-------:|------------------:|------------------:|
| election_2024 | ES       |     36 |      0.5   |        0.483 | -0.019 |                 0 |                 2 |
| election_2024 | NQ       |     36 |      0.518 |        0.497 | -0.029 |                 0 |                 6 |
| election_2024 | RTY      |     36 |      0.489 |        0.481 | -0.008 |                 0 |                 5 |
| election_2024 | ZB       |     36 |      0.523 |        0.527 | -0.002 |                 0 |                 0 |
| election_2024 | ZN       |     36 |      0.524 |        0.524 | -0.004 |                 1 |                 4 |
| election_2024 | ZT       |     36 |      0.538 |        0.527 | -0.019 |                 0 |                 8 |
| midterms_2026 | ES       |     36 |      0.479 |        0.482 |  0.011 |                 0 |                 1 |
| midterms_2026 | NQ       |     36 |      0.51  |        0.502 | -0.002 |                 0 |                 1 |
| midterms_2026 | RTY      |     36 |      0.48  |        0.475 | -0.009 |                 0 |                 0 |
| midterms_2026 | ZB       |     36 |      0.494 |        0.508 |  0.028 |                 0 |                 0 |
| midterms_2026 | ZN       |     36 |      0.508 |        0.469 | -0.038 |                 0 |                 7 |
| midterms_2026 | ZT       |     36 |      0.524 |        0.494 | -0.044 |                 0 |                 4 |

## Walk-forward, magnitude: other feature sets (mean AUC)

| event         | features                       |   auc |
|:--------------|:-------------------------------|------:|
| election_2024 | AR (own past returns)          | 0.494 |
| election_2024 | CME + time + Kalshi activity   | 0.525 |
| election_2024 | CME + time + Kalshi prob moves | 0.51  |
| midterms_2026 | AR (own past returns)          | 0.503 |
| midterms_2026 | CME + time + Kalshi activity   | 0.502 |
| midterms_2026 | CME + time + Kalshi prob moves | 0.494 |

## Cross-event, magnitude (train on one election, test on the other's night)

| train         | test          | model            |   runs |   auc_base |   auc_kalshi |   gain |   gain_ci_above_0 |   gain_ci_below_0 |
|:--------------|:--------------|:-----------------|-------:|-----------:|-------------:|-------:|------------------:|------------------:|
| election_2024 | midterms_2026 | CatBoost         |     18 |      0.581 |        0.563 | -0.018 |                 1 |                 2 |
| election_2024 | midterms_2026 | LightGBM         |     18 |      0.583 |        0.58  | -0.003 |                 2 |                 1 |
| election_2024 | midterms_2026 | XGBoost          |     18 |      0.591 |        0.571 | -0.02  |                 0 |                 3 |
| election_2024 | midterms_2026 | elastic net      |     18 |      0.593 |        0.592 | -0.001 |                 1 |                 0 |
| election_2024 | midterms_2026 | logistic         |     18 |      0.594 |        0.593 | -0.001 |                 1 |                 1 |
| election_2024 | midterms_2026 | neural net (MLP) |     18 |      0.552 |        0.562 |  0.01  |                 2 |                 1 |
| election_2024 | midterms_2026 | random forest    |     18 |      0.567 |        0.558 | -0.008 |                 1 |                 1 |
| midterms_2026 | election_2024 | CatBoost         |     18 |      0.545 |        0.535 | -0.01  |                 1 |                 2 |
| midterms_2026 | election_2024 | LightGBM         |     18 |      0.545 |        0.541 | -0.004 |                 0 |                 1 |
| midterms_2026 | election_2024 | XGBoost          |     18 |      0.545 |        0.541 | -0.005 |                 0 |                 1 |
| midterms_2026 | election_2024 | elastic net      |     18 |      0.558 |        0.547 | -0.01  |                 1 |                 1 |
| midterms_2026 | election_2024 | logistic         |     18 |      0.546 |        0.536 | -0.01  |                 0 |                 1 |
| midterms_2026 | election_2024 | neural net (MLP) |     18 |      0.55  |        0.492 | -0.059 |                 0 |                 5 |
| midterms_2026 | election_2024 | random forest    |     18 |      0.554 |        0.545 | -0.01  |                 0 |                 0 |

| train         | test          | target   |   runs |   auc_base |   auc_kalshi |   gain |   gain_ci_above_0 |   gain_ci_below_0 |
|:--------------|:--------------|:---------|-------:|-----------:|-------------:|-------:|------------------:|------------------:|
| election_2024 | midterms_2026 | ES       |     21 |      0.58  |        0.589 |  0.009 |                 3 |                 1 |
| election_2024 | midterms_2026 | NQ       |     21 |      0.591 |        0.569 | -0.022 |                 1 |                 0 |
| election_2024 | midterms_2026 | RTY      |     21 |      0.6   |        0.599 | -0.001 |                 0 |                 1 |
| election_2024 | midterms_2026 | ZB       |     21 |      0.568 |        0.543 | -0.025 |                 2 |                 1 |
| election_2024 | midterms_2026 | ZN       |     21 |      0.545 |        0.553 |  0.008 |                 1 |                 2 |
| election_2024 | midterms_2026 | ZT       |     21 |      0.597 |        0.592 | -0.004 |                 1 |                 4 |
| midterms_2026 | election_2024 | ES       |     21 |      0.55  |        0.532 | -0.017 |                 1 |                 3 |
| midterms_2026 | election_2024 | NQ       |     21 |      0.548 |        0.529 | -0.019 |                 0 |                 2 |
| midterms_2026 | election_2024 | RTY      |     21 |      0.559 |        0.546 | -0.013 |                 0 |                 1 |
| midterms_2026 | election_2024 | ZB       |     21 |      0.55  |        0.541 | -0.009 |                 0 |                 0 |
| midterms_2026 | election_2024 | ZN       |     21 |      0.533 |        0.512 | -0.021 |                 1 |                 4 |
| midterms_2026 | election_2024 | ZT       |     21 |      0.555 |        0.542 | -0.012 |                 0 |                 1 |

## Walk-forward direction: net ticks after 1 tick per round trip (sum over targets and horizons)

| event         | model                     |   CME + time |   CME + time + Kalshi |
|:--------------|:--------------------------|-------------:|----------------------:|
| election_2024 | CatBoost                  |        -5877 |                 -5722 |
| election_2024 | LightGBM                  |        -6373 |                 -8032 |
| election_2024 | XGBoost                   |        -6225 |                 -7928 |
| election_2024 | baseline (train up-share) |        -4749 |                   nan |
| election_2024 | elastic net               |        -3963 |                 -3984 |
| election_2024 | logistic                  |        -5427 |                 -2526 |
| election_2024 | neural net (MLP)          |        -2086 |                 -4326 |
| election_2024 | random forest             |        -1362 |                 -2659 |
| midterms_2026 | CatBoost                  |         -744 |                   -28 |
| midterms_2026 | LightGBM                  |         -794 |                   323 |
| midterms_2026 | XGBoost                   |         1428 |                   365 |
| midterms_2026 | baseline (train up-share) |         2081 |                   nan |
| midterms_2026 | elastic net               |         -199 |                 -3748 |
| midterms_2026 | logistic                  |         -416 |                 -7351 |
| midterms_2026 | neural net (MLP)          |        -5424 |                 -1172 |
| midterms_2026 | random forest             |         2098 |                 -2477 |
