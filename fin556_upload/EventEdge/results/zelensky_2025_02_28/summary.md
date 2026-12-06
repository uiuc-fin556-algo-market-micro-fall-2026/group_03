# Order-book backtest summary: zelensky_2025_02_28

Model trained on `train` days only, then applied unchanged to a held-out normal day (`control`) and to the event days (`event`). AUC 0.5 = no information. Only seconds where the mid moved are scored.

## AUC by day

|   horizon_s | date              | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|:------------------|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250205          | control |                         0.767 |                        0.5 |                         0.754 |                      0.757 |
|           1 | 20250228          | event   |                         0.607 |                        0.5 |                         0.614 |                      0.612 |
|           1 | train (in-sample) | train   |                       nan     |                      nan   |                         0.68  |                    nan     |
|          10 | 20250205          | control |                         0.571 |                        0.5 |                         0.578 |                      0.582 |
|          10 | 20250228          | event   |                         0.532 |                        0.5 |                         0.529 |                      0.521 |
|          10 | train (in-sample) | train   |                       nan     |                      nan   |                         0.558 |                    nan     |

## Hit rate by day

|   horizon_s | date              | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|:------------------|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250205          | control |                         0.696 |                      0.512 |                         0.69  |                      0.695 |
|           1 | 20250228          | event   |                         0.575 |                      0.506 |                         0.581 |                      0.579 |
|           1 | train (in-sample) | train   |                       nan     |                    nan     |                         0.632 |                    nan     |
|          10 | 20250205          | control |                         0.551 |                      0.526 |                         0.561 |                      0.557 |
|          10 | 20250228          | event   |                         0.527 |                      0.5   |                         0.522 |                      0.517 |
|          10 | train (in-sample) | train   |                       nan     |                    nan     |                         0.543 |                    nan     |

## Net ticks after 1 tick per round trip (non-overlapping trades)

|   horizon_s |     date | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|---------:|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250205 | control |                        -13792 |                          0 |                        -13358 |                     -13280 |
|           1 | 20250228 | event   |                        -13326 |                          0 |                        -13562 |                     -13274 |
|          10 | 20250205 | control |                         -1272 |                          0 |                         -1024 |                       -962 |
|          10 | 20250228 | event   |                         -1160 |                          0 |                         -1173 |                      -1130 |

## Liquidity: event days vs normal days (per-minute averages)

| role           |   spread_ticks |   depth_l1 |   depth_l5 |   cancels_per_s |   volume_per_s |   abs_move_ticks_per_s |   lambda_ticks_per_100 |
|:---------------|---------------:|-----------:|-----------:|----------------:|---------------:|-----------------------:|-----------------------:|
| control        |          1.008 |     43.739 |    373.493 |         112.027 |         34.511 |                  0.468 |                  0.771 |
| event          |          1.017 |     15.703 |    184.023 |         188.363 |         76.497 |                  1.085 |                  1.523 |
| train          |          1.006 |     33.474 |    329.396 |         149.495 |         53.141 |                  0.663 |                  0.923 |
| event / normal |          1.01  |      0.426 |      0.535 |           1.375 |          1.63  |                  1.813 |                  1.746 |

Plots: `liquidity.png`, `book_auc_by_tau.png`.
