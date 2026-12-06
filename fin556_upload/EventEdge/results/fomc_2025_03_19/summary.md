# Order-book backtest summary: fomc_2025_03_19

Model trained on `train` days only, then applied unchanged to a held-out normal day (`control`) and to the event days (`event`). AUC 0.5 = no information. Only seconds where the mid moved are scored.

## AUC by day

|   horizon_s | date              | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|:------------------|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250319          | event   |                         0.613 |                        0.5 |                         0.607 |                      0.609 |
|           1 | 20250320          | post    |                         0.622 |                        0.5 |                         0.62  |                      0.62  |
|           1 | 20250327          | control |                         0.641 |                        0.5 |                         0.645 |                      0.644 |
|           1 | train (in-sample) | train   |                       nan     |                      nan   |                         0.626 |                    nan     |
|          10 | 20250319          | event   |                         0.502 |                        0.5 |                         0.506 |                      0.532 |
|          10 | 20250320          | post    |                         0.509 |                        0.5 |                         0.538 |                      0.527 |
|          10 | 20250327          | control |                         0.487 |                        0.5 |                         0.533 |                      0.531 |
|          10 | train (in-sample) | train   |                       nan     |                      nan   |                         0.541 |                    nan     |

## Hit rate by day

|   horizon_s | date              | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|:------------------|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250319          | event   |                         0.577 |                      0.498 |                         0.579 |                      0.579 |
|           1 | 20250320          | post    |                         0.584 |                      0.497 |                         0.583 |                      0.583 |
|           1 | 20250327          | control |                         0.6   |                      0.493 |                         0.607 |                      0.605 |
|           1 | train (in-sample) | train   |                       nan     |                    nan     |                         0.589 |                    nan     |
|          10 | 20250319          | event   |                         0.501 |                      0.507 |                         0.503 |                      0.523 |
|          10 | 20250320          | post    |                         0.504 |                      0.488 |                         0.529 |                      0.511 |
|          10 | 20250327          | control |                         0.509 |                      0.493 |                         0.52  |                      0.514 |
|          10 | train (in-sample) | train   |                       nan     |                    nan     |                         0.534 |                    nan     |

## Net ticks after 1 tick per round trip (non-overlapping trades)

|   horizon_s |     date | role    |   LightGBM, all book features |   baseline: train up-share |   logistic, all book features |   logistic, imbalance only |
|------------:|---------:|:--------|------------------------------:|---------------------------:|------------------------------:|---------------------------:|
|           1 | 20250319 | event   |                        -10992 |                          0 |                        -10526 |                     -10472 |
|           1 | 20250320 | post    |                        -11054 |                          0 |                        -10798 |                     -10858 |
|           1 | 20250327 | control |                        -11526 |                          0 |                        -11092 |                     -11080 |
|          10 | 20250319 | event   |                         -1086 |                          0 |                          -728 |                       -454 |
|          10 | 20250320 | post    |                          -998 |                          0 |                          -858 |                       -724 |
|          10 | 20250327 | control |                         -1274 |                          0 |                          -714 |                       -686 |

## Liquidity: event days vs normal days (per-minute averages)

| role           |   spread_ticks |   depth_l1 |   depth_l5 |   cancels_per_s |   volume_per_s |   abs_move_ticks_per_s |   lambda_ticks_per_100 |
|:---------------|---------------:|-----------:|-----------:|----------------:|---------------:|-----------------------:|-----------------------:|
| control        |          1.02  |     27.537 |    313.684 |         164.314 |         47.76  |                  0.727 |                  0.913 |
| event          |          1.107 |     16.113 |    162.314 |         155.075 |         52.777 |                  0.982 |                  1.736 |
| post           |          1.051 |     20.488 |    223.824 |         140.273 |         47.919 |                  0.808 |                  1.205 |
| train          |          1.125 |     14.186 |    145.086 |         114.228 |         30.252 |                  0.752 |                  1.885 |
| event / normal |          1.016 |      0.862 |      0.803 |           1.182 |          1.459 |                  1.32  |                  1.112 |
| post / normal  |          0.965 |      1.096 |      1.108 |           1.07  |          1.325 |                  1.087 |                  0.772 |

Plots: `liquidity.png`, `book_auc_by_tau.png`.
