# Order-book backtest summary: stress_opens_2025

Model trained on `train` days only, then applied unchanged to a held-out normal day (`control`) and to the event days (`event`). AUC 0.5 = no information. Only seconds where the mid moved are scored.

## AUC by day

|   horizon_s | date              | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|:------------------|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250205          | control |                         0.623 |                        0.5 |                         0.624 |                      0.625 |
|           1 | 20250211          | control |                         0.701 |                        0.5 |                         0.692 |                      0.716 |
|           1 | 20250220          | control |                         0.626 |                        0.5 |                         0.63  |                      0.633 |
|           1 | 20250226          | control |                         0.608 |                        0.5 |                         0.602 |                      0.607 |
|           1 | 20250407          | event   |                         0.496 |                        0.5 |                         0.504 |                      0.52  |
|           1 | 20250410          | event   |                         0.517 |                        0.5 |                         0.521 |                      0.522 |
|           1 | train (in-sample) | train   |                       nan     |                      nan   |                         0.58  |                    nan     |
|          10 | 20250205          | control |                         0.528 |                        0.5 |                         0.533 |                      0.54  |
|          10 | 20250211          | control |                         0.536 |                        0.5 |                         0.533 |                      0.581 |
|          10 | 20250220          | control |                         0.518 |                        0.5 |                         0.521 |                      0.541 |
|          10 | 20250226          | control |                         0.524 |                        0.5 |                         0.53  |                      0.529 |
|          10 | 20250407          | event   |                         0.469 |                        0.5 |                         0.466 |                      0.505 |
|          10 | 20250410          | event   |                         0.504 |                        0.5 |                         0.505 |                      0.506 |
|          10 | train (in-sample) | train   |                       nan     |                      nan   |                         0.549 |                    nan     |

## Hit rate by day

|   horizon_s | date              | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|:------------------|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250205          | control |                         0.579 |                      0.49  |                         0.586 |                      0.592 |
|           1 | 20250211          | control |                         0.638 |                      0.486 |                         0.634 |                      0.662 |
|           1 | 20250220          | control |                         0.592 |                      0.513 |                         0.589 |                      0.596 |
|           1 | 20250226          | control |                         0.578 |                      0.478 |                         0.577 |                      0.578 |
|           1 | 20250407          | event   |                         0.493 |                      0.496 |                         0.505 |                      0.515 |
|           1 | 20250410          | event   |                         0.51  |                      0.506 |                         0.515 |                      0.514 |
|           1 | train (in-sample) | train   |                       nan     |                    nan     |                         0.558 |                    nan     |
|          10 | 20250205          | control |                         0.522 |                      0.481 |                         0.52  |                      0.519 |
|          10 | 20250211          | control |                         0.524 |                      0.496 |                         0.517 |                      0.552 |
|          10 | 20250220          | control |                         0.505 |                      0.519 |                         0.505 |                      0.532 |
|          10 | 20250226          | control |                         0.53  |                      0.457 |                         0.514 |                      0.52  |
|          10 | 20250407          | event   |                         0.479 |                      0.497 |                         0.478 |                      0.503 |
|          10 | 20250410          | event   |                         0.504 |                      0.535 |                         0.495 |                      0.51  |
|          10 | train (in-sample) | train   |                       nan     |                    nan     |                         0.536 |                    nan     |

## Net ticks after 1 tick per round trip (non-overlapping trades)

|   horizon_s |     date | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|---------:|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250205 | control |                         -2601 |                          0 |                         -2358 |                      -2270 |
|           1 | 20250211 | control |                         -2462 |                          0 |                         -2073 |                      -1798 |
|           1 | 20250220 | control |                         -2560 |                          0 |                         -2252 |                      -2140 |
|           1 | 20250226 | control |                         -2432 |                          0 |                         -2330 |                      -2166 |
|           1 | 20250407 | event   |                         -5871 |                          0 |                         -5416 |                      -4600 |
|           1 | 20250410 | event   |                         -4453 |                          0 |                         -4526 |                      -4933 |
|          10 | 20250205 | control |                          -290 |                          0 |                          -146 |                        -62 |
|          10 | 20250211 | control |                          -273 |                          0 |                          -200 |                        -30 |
|          10 | 20250220 | control |                          -176 |                          0 |                           -92 |                        -79 |
|          10 | 20250226 | control |                          -240 |                          0 |                          -172 |                        -46 |
|          10 | 20250407 | event   |                         -2082 |                          0 |                         -1798 |                       -658 |
|          10 | 20250410 | event   |                          -498 |                          0 |                          -302 |                       -276 |

## Liquidity: event days vs normal days (per-minute averages)

| role           |   spread_ticks |   depth_l1 |   depth_l5 |   cancels_per_s |   volume_per_s |   abs_move_ticks_per_s |   lambda_ticks_per_100 |
|:---------------|---------------:|-----------:|-----------:|----------------:|---------------:|-----------------------:|-----------------------:|
| control        |          1.014 |     30.854 |    286.689 |         208.117 |         75.957 |                  0.807 |                  0.948 |
| event          |          1.755 |      4.603 |     49.384 |         399.872 |        120.474 |                  4.214 |                  4.496 |
| train          |          1.127 |     16.666 |    190.856 |         256.239 |         77.783 |                  1.56  |                  1.875 |
| event / normal |          1.641 |      0.192 |      0.206 |           1.726 |          1.568 |                  3.584 |                  3.186 |

Plots: `liquidity.png`, `book_auc_by_tau.png`.
