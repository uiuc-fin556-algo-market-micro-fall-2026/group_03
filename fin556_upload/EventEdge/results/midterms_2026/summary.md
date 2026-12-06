# Backtest summary: midterms_2026

## Does adding Kalshi help? (logistic model, test-set AUC)

AUC 0.5 = no information. `perm p` = share of 200 shuffled-label refits that beat the real AUC (small = unlikely to be luck). Labels overlap for horizons > 1 min, so treat p-values as optimistic.

| split                      | target   |   horizon_min |   AUC CME only |   AUC CME + Kalshi |   AUC CME + Kalshi prob changes only |   AUC CME + Kalshi activity only |   perm p (CME + Kalshi) |   n_test |
|:---------------------------|:---------|--------------:|---------------:|-------------------:|-------------------------------------:|---------------------------------:|------------------------:|---------:|
| night_first_to_second_half | ESZ6     |             1 |          0.496 |              0.573 |                                0.57  |                            0.555 |                   0.089 |      179 |
| night_first_to_second_half | ESZ6     |             5 |          0.463 |              0.594 |                                0.503 |                            0.601 |                   0.188 |      175 |
| night_first_to_second_half | ESZ6     |            15 |          0.622 |              0.756 |                                0.575 |                            0.762 |                   0.069 |      165 |
| night_first_to_second_half | NQZ6     |             1 |          0.61  |              0.576 |                                0.538 |                            0.552 |                   0.04  |      179 |
| night_first_to_second_half | NQZ6     |             5 |          0.466 |              0.644 |                                0.445 |                            0.668 |                   0.089 |      175 |
| night_first_to_second_half | NQZ6     |            15 |          0.663 |              0.732 |                                0.563 |                            0.747 |                   0.03  |      165 |
| night_first_to_second_half | RTYZ6    |             1 |          0.527 |              0.527 |                                0.514 |                            0.578 |                   0.307 |      179 |
| night_first_to_second_half | RTYZ6    |             5 |          0.456 |              0.573 |                                0.46  |                            0.598 |                   0.228 |      175 |
| night_first_to_second_half | RTYZ6    |            15 |          0.528 |              0.693 |                                0.641 |                            0.627 |                   0.059 |      165 |
| night_first_to_second_half | ZBZ6     |             1 |          0.484 |              0.608 |                                0.488 |                            0.636 |                   0.079 |      179 |
| night_first_to_second_half | ZBZ6     |             5 |          0.612 |              0.736 |                                0.505 |                            0.744 |                   0.01  |      175 |
| night_first_to_second_half | ZBZ6     |            15 |          0.761 |              0.591 |                                0.716 |                            0.638 |                   0.228 |      165 |
| night_first_to_second_half | ZNZ6     |             1 |          0.636 |              0.62  |                                0.596 |                            0.65  |                   0.158 |      179 |
| night_first_to_second_half | ZNZ6     |             5 |          0.543 |              0.711 |                                0.553 |                            0.703 |                   0.02  |      175 |
| night_first_to_second_half | ZNZ6     |            15 |          0.633 |              0.651 |                                0.662 |                            0.657 |                   0.059 |      165 |
| night_first_to_second_half | ZTZ6     |             1 |          0.683 |              0.683 |                                0.681 |                            0.668 |                   0.03  |      179 |
| night_first_to_second_half | ZTZ6     |             5 |          0.646 |              0.767 |                                0.593 |                            0.744 |                   0.01  |      175 |
| night_first_to_second_half | ZTZ6     |            15 |          0.65  |              0.697 |                                0.571 |                            0.714 |                   0.04  |      165 |
| pre_event_to_night         | ESZ6     |             1 |          0.49  |              0.409 |                                0.429 |                            0.469 |                   0.99  |      329 |
| pre_event_to_night         | ESZ6     |             5 |          0.541 |              0.333 |                                0.395 |                            0.461 |                   1     |      325 |
| pre_event_to_night         | ESZ6     |            15 |          0.426 |              0.346 |                                0.427 |                            0.485 |                   1     |      315 |
| pre_event_to_night         | NQZ6     |             1 |          0.481 |              0.452 |                                0.5   |                            0.46  |                   0.842 |      329 |
| pre_event_to_night         | NQZ6     |             5 |          0.492 |              0.373 |                                0.462 |                            0.443 |                   0.97  |      325 |
| pre_event_to_night         | NQZ6     |            15 |          0.533 |              0.427 |                                0.467 |                            0.531 |                   0.812 |      315 |
| pre_event_to_night         | RTYZ6    |             1 |          0.561 |              0.505 |                                0.537 |                            0.516 |                   0.446 |      329 |
| pre_event_to_night         | RTYZ6    |             5 |          0.581 |              0.652 |                                0.608 |                            0.548 |                   0.01  |      325 |
| pre_event_to_night         | RTYZ6    |            15 |          0.469 |              0.507 |                                0.533 |                            0.48  |                   0.396 |      315 |
| pre_event_to_night         | ZBZ6     |             1 |          0.67  |              0.584 |                                0.558 |                            0.678 |                   0.109 |      329 |
| pre_event_to_night         | ZBZ6     |             5 |          0.599 |              0.491 |                                0.478 |                            0.519 |                   0.564 |      325 |
| pre_event_to_night         | ZBZ6     |            15 |          0.478 |              0.605 |                                0.616 |                            0.429 |                   0.188 |      315 |
| pre_event_to_night         | ZNZ6     |             1 |          0.639 |              0.585 |                                0.598 |                            0.612 |                   0.04  |      329 |
| pre_event_to_night         | ZNZ6     |             5 |          0.594 |              0.557 |                                0.57  |                            0.543 |                   0.228 |      325 |
| pre_event_to_night         | ZNZ6     |            15 |          0.472 |              0.621 |                                0.622 |                            0.432 |                   0.099 |      315 |
| pre_event_to_night         | ZTZ6     |             1 |          0.56  |              0.542 |                                0.492 |                            0.598 |                   0.198 |      329 |
| pre_event_to_night         | ZTZ6     |             5 |          0.633 |              0.542 |                                0.55  |                            0.585 |                   0.436 |      325 |
| pre_event_to_night         | ZTZ6     |            15 |          0.611 |              0.712 |                                0.695 |                            0.585 |                   0.01  |      315 |

## Average over targets and horizons

| split                      | model                                    |   auc |   hit_rate |   net_ticks |
|:---------------------------|:-----------------------------------------|------:|-----------:|------------:|
| night_first_to_second_half | LightGBM, CME + Kalshi                   | 0.577 |      0.533 |      79.083 |
| night_first_to_second_half | LightGBM, CME only                       | 0.571 |      0.535 |     116.111 |
| night_first_to_second_half | baseline: always predict train up-share  | 0.5   |      0.515 |     -63.861 |
| night_first_to_second_half | logistic, CME + Kalshi                   | 0.652 |      0.545 |      -6.472 |
| night_first_to_second_half | logistic, CME + Kalshi activity only     | 0.658 |      0.539 |     -40.167 |
| night_first_to_second_half | logistic, CME + Kalshi prob changes only | 0.565 |      0.514 |      21.833 |
| night_first_to_second_half | logistic, CME only                       | 0.582 |      0.536 |       0.667 |
| pre_event_to_night         | LightGBM, CME + Kalshi                   | 0.507 |      0.494 |     -20.861 |
| pre_event_to_night         | LightGBM, CME only                       | 0.531 |      0.484 |    -168.389 |
| pre_event_to_night         | baseline: always predict train up-share  | 0.5   |      0.509 |     222.611 |
| pre_event_to_night         | logistic, CME + Kalshi                   | 0.513 |      0.516 |     276.556 |
| pre_event_to_night         | logistic, CME + Kalshi activity only     | 0.521 |      0.51  |      -2.528 |
| pre_event_to_night         | logistic, CME + Kalshi prob changes only | 0.53  |      0.488 |      73.139 |
| pre_event_to_night         | logistic, CME only                       | 0.546 |      0.505 |    -164.667 |

## Lead-lag on election night

corr(change in senate_D, CME return L minutes later). L < 0: CME moved first; L > 0: Kalshi moved first.

|       |   peak lag (min) |   corr at peak |   corr at L=-1 |   corr at L=+1 |
|:------|-----------------:|---------------:|---------------:|---------------:|
| ESZ6  |               -1 |         -0.178 |         -0.178 |         -0.051 |
| NQZ6  |               -1 |         -0.182 |         -0.182 |         -0.059 |
| RTYZ6 |               -1 |         -0.157 |         -0.157 |         -0.053 |
| ZNZ6  |               12 |         -0.144 |          0.028 |          0.061 |
| ZBZ6  |               11 |         -0.129 |          0.043 |          0.022 |
| ZTZ6  |               12 |         -0.133 |          0.045 |          0.016 |

## Pricing regression (CME return on probability change, election night)

beta = bp move for a full 0 -> 1 move in the probability. HAC t-stats.

| instrument   | signal   |   step_min |   n |   beta_bp_per_unit_prob |   t_stat |   p_value |    r2 |
|:-------------|:---------|-----------:|----:|------------------------:|---------:|----------:|------:|
| ESZ6         | senate_D |          1 | 359 |                 -81.505 |   -1.271 |     0.204 | 0.008 |
| NQZ6         | senate_D |          1 | 359 |                -164.267 |   -1.247 |     0.212 | 0.009 |
| RTYZ6        | senate_D |          1 | 359 |                  32.009 |    0.547 |     0.584 | 0.001 |
| ZNZ6         | senate_D |          1 | 359 |                  13.777 |    0.747 |     0.455 | 0.002 |
| ZBZ6         | senate_D |          1 | 359 |                  18.133 |    0.488 |     0.626 | 0.001 |
| ZTZ6         | senate_D |          1 | 359 |                   7.359 |    1.549 |     0.121 | 0.006 |
| ESZ6         | senate_D |          5 |  71 |                -250.961 |   -1.33  |     0.183 | 0.078 |
| NQZ6         | senate_D |          5 |  71 |                -516.651 |   -1.354 |     0.176 | 0.1   |
| RTYZ6        | senate_D |          5 |  71 |                 -94.551 |   -0.908 |     0.364 | 0.015 |
| ZNZ6         | senate_D |          5 |  71 |                  47.739 |    0.767 |     0.443 | 0.028 |
| ZBZ6         | senate_D |          5 |  71 |                  81.214 |    0.665 |     0.506 | 0.021 |
| ZTZ6         | senate_D |          5 |  71 |                  17.752 |    1.18  |     0.238 | 0.046 |
| ESZ6         | senate_D |         15 |  23 |                 -73.552 |   -1.232 |     0.218 | 0.024 |
| NQZ6         | senate_D |         15 |  23 |                -191.53  |   -1.157 |     0.247 | 0.049 |
| RTYZ6        | senate_D |         15 |  23 |                  26.081 |    0.992 |     0.321 | 0.003 |
| ZNZ6         | senate_D |         15 |  23 |                  22.418 |    0.568 |     0.57  | 0.018 |
| ZBZ6         | senate_D |         15 |  23 |                   9.568 |    0.14  |     0.888 | 0.001 |
| ZTZ6         | senate_D |         15 |  23 |                   9.752 |    1.123 |     0.261 | 0.055 |
| ESZ6         | house_D  |          1 | 359 |                 549.213 |    2.157 |     0.031 | 0.021 |
| NQZ6         | house_D  |          1 | 359 |                 839.233 |    1.823 |     0.068 | 0.014 |
| RTYZ6        | house_D  |          1 | 359 |                 569.429 |    2.391 |     0.017 | 0.021 |
| ZNZ6         | house_D  |          1 | 359 |                  26.859 |    0.308 |     0.758 | 0     |
| ZBZ6         | house_D  |          1 | 359 |                 -19.596 |   -0.143 |     0.886 | 0     |
| ZTZ6         | house_D  |          1 | 359 |                 -15.33  |   -0.639 |     0.523 | 0.001 |
| ESZ6         | house_D  |          5 |  71 |                 688.903 |    1.639 |     0.101 | 0.029 |
| NQZ6         | house_D  |          5 |  71 |                 818.81  |    1.187 |     0.235 | 0.013 |
| RTYZ6        | house_D  |          5 |  71 |                 555.107 |    1.543 |     0.123 | 0.025 |
| ZNZ6         | house_D  |          5 |  71 |                -169.694 |   -1.25  |     0.211 | 0.018 |
| ZBZ6         | house_D  |          5 |  71 |                -173.41  |   -0.662 |     0.508 | 0.005 |
| ZTZ6         | house_D  |          5 |  71 |                 -78.669 |   -2.103 |     0.035 | 0.045 |
| ESZ6         | house_D  |         15 |  23 |                -270.957 |   -0.472 |     0.637 | 0.008 |
| NQZ6         | house_D  |         15 |  23 |               -1040.71  |   -0.89  |     0.374 | 0.037 |
| RTYZ6        | house_D  |         15 |  23 |                 327.111 |    0.999 |     0.318 | 0.014 |
| ZNZ6         | house_D  |         15 |  23 |                 208.449 |    1.008 |     0.313 | 0.04  |
| ZBZ6         | house_D  |         15 |  23 |                 183.11  |    0.495 |     0.621 | 0.008 |
| ZTZ6         | house_D  |         15 |  23 |                  49.463 |    0.854 |     0.393 | 0.037 |
| ESZ6         | sweep_DD |          1 | 359 |                 -44.988 |   -0.855 |     0.392 | 0.005 |
| NQZ6         | sweep_DD |          1 | 359 |                -100.357 |   -1.065 |     0.287 | 0.008 |
| RTYZ6        | sweep_DD |          1 | 359 |                 -12.377 |   -0.21  |     0.834 | 0     |
| ZNZ6         | sweep_DD |          1 | 359 |                   4.094 |    0.22  |     0.826 | 0     |
| ZBZ6         | sweep_DD |          1 | 359 |                   8.386 |    0.249 |     0.803 | 0     |
| ZTZ6         | sweep_DD |          1 | 359 |                   4.593 |    0.77  |     0.442 | 0.005 |
| ESZ6         | sweep_DD |          5 |  71 |                 -64.765 |   -0.562 |     0.574 | 0.008 |
| NQZ6         | sweep_DD |          5 |  71 |                -179.829 |   -0.708 |     0.479 | 0.018 |
| RTYZ6        | sweep_DD |          5 |  71 |                  35.932 |    0.596 |     0.551 | 0.003 |
| ZNZ6         | sweep_DD |          5 |  71 |                  34.176 |    0.806 |     0.42  | 0.021 |
| ZBZ6         | sweep_DD |          5 |  71 |                  57.477 |    0.74  |     0.459 | 0.016 |
| ZTZ6         | sweep_DD |          5 |  71 |                   5.64  |    0.52  |     0.603 | 0.007 |
| ESZ6         | sweep_DD |         15 |  23 |                 -77.345 |   -0.991 |     0.322 | 0.029 |
| NQZ6         | sweep_DD |         15 |  23 |                -196.053 |   -1.001 |     0.317 | 0.056 |
| RTYZ6        | sweep_DD |         15 |  23 |                  30.011 |    0.669 |     0.503 | 0.005 |
| ZNZ6         | sweep_DD |         15 |  23 |                  10.71  |    0.269 |     0.788 | 0.004 |
| ZBZ6         | sweep_DD |         15 |  23 |                 -13.624 |   -0.2   |     0.842 | 0.002 |
| ZTZ6         | sweep_DD |         15 |  23 |                   6.085 |    0.678 |     0.498 | 0.024 |
| ESZ6         | sweep_RR |          1 | 359 |                 -66.616 |   -0.638 |     0.523 | 0.002 |
| NQZ6         | sweep_RR |          1 | 359 |                 -46.062 |   -0.284 |     0.777 | 0     |
| RTYZ6        | sweep_RR |          1 | 359 |                -184.414 |   -1.635 |     0.102 | 0.011 |
| ZNZ6         | sweep_RR |          1 | 359 |                  18.147 |    0.479 |     0.632 | 0.001 |
| ZBZ6         | sweep_RR |          1 | 359 |                 -43.21  |   -0.652 |     0.514 | 0.001 |
| ZTZ6         | sweep_RR |          1 | 359 |                   9.813 |    0.835 |     0.404 | 0.003 |
| ESZ6         | sweep_RR |          5 |  71 |                 206.744 |    0.527 |     0.598 | 0.002 |
| NQZ6         | sweep_RR |          5 |  71 |                1045.75  |    1.384 |     0.166 | 0.014 |
| RTYZ6        | sweep_RR |          5 |  71 |                 -78.154 |   -0.205 |     0.837 | 0     |
| ZNZ6         | sweep_RR |          5 |  71 |                -195.86  |   -1.704 |     0.088 | 0.017 |
| ZBZ6         | sweep_RR |          5 |  71 |                -230.245 |   -1.063 |     0.288 | 0.006 |
| ZTZ6         | sweep_RR |          5 |  71 |                 -71.3   |   -2.308 |     0.021 | 0.026 |
| ESZ6         | sweep_RR |         15 |  23 |                 674.871 |    1.163 |     0.245 | 0.047 |
| NQZ6         | sweep_RR |         15 |  23 |                1800.73  |    1.691 |     0.091 | 0.1   |
| RTYZ6        | sweep_RR |         15 |  23 |                 190.964 |    0.437 |     0.662 | 0.004 |
| ZNZ6         | sweep_RR |         15 |  23 |                -385.891 |   -2.799 |     0.005 | 0.122 |
| ZBZ6         | sweep_RR |         15 |  23 |                -627.889 |   -2.039 |     0.041 | 0.085 |
| ZTZ6         | sweep_RR |         15 |  23 |                -108.379 |   -2.485 |     0.013 | 0.158 |
| ESZ6         | split_DR |          1 | 359 |                  37.22  |    1.138 |     0.255 | 0.003 |
| NQZ6         | split_DR |          1 | 359 |                 124.735 |    2.084 |     0.037 | 0.009 |
| RTYZ6        | split_DR |          1 | 359 |                  35.601 |    0.877 |     0.381 | 0.002 |
| ZNZ6         | split_DR |          1 | 359 |                  -3.051 |   -0.223 |     0.824 | 0     |
| ZBZ6         | split_DR |          1 | 359 |                 -20.128 |   -0.987 |     0.323 | 0.002 |
| ZTZ6         | split_DR |          1 | 359 |                  -1.777 |   -0.408 |     0.683 | 0.001 |
| ESZ6         | split_DR |          5 |  71 |                  60.904 |    0.728 |     0.466 | 0.005 |
| NQZ6         | split_DR |          5 |  71 |                 187.489 |    1.349 |     0.177 | 0.015 |
| RTYZ6        | split_DR |          5 |  71 |                 -18.978 |   -0.202 |     0.84  | 0.001 |
| ZNZ6         | split_DR |          5 |  71 |                 -44.879 |   -1.093 |     0.274 | 0.028 |
| ZBZ6         | split_DR |          5 |  71 |                 -71.294 |   -1.025 |     0.305 | 0.019 |
| ZTZ6         | split_DR |          5 |  71 |                  -7.618 |   -0.562 |     0.574 | 0.009 |
| ESZ6         | split_DR |         15 |  23 |                 178.881 |    2.436 |     0.015 | 0.131 |
| NQZ6         | split_DR |         15 |  23 |                 379.366 |    2.094 |     0.036 | 0.176 |
| RTYZ6        | split_DR |         15 |  23 |                  54.046 |    1.78  |     0.075 | 0.014 |
| ZNZ6         | split_DR |         15 |  23 |                 -65.348 |   -1.673 |     0.094 | 0.138 |
| ZBZ6         | split_DR |         15 |  23 |                 -85.592 |   -1.268 |     0.205 | 0.063 |
| ZTZ6         | split_DR |         15 |  23 |                 -18.54  |   -1.995 |     0.046 | 0.183 |
| ESZ6         | split_RD |          1 | 359 |                -335.139 |   -1.579 |     0.114 | 0.007 |
| NQZ6         | split_RD |          1 | 359 |                -689.384 |   -1.417 |     0.156 | 0.009 |
| RTYZ6        | split_RD |          1 | 359 |                -324.994 |   -1.76  |     0.078 | 0.006 |
| ZNZ6         | split_RD |          1 | 359 |                  99.482 |    1.002 |     0.316 | 0.004 |
| ZBZ6         | split_RD |          1 | 359 |                 260.961 |    1.391 |     0.164 | 0.01  |
| ZTZ6         | split_RD |          1 | 359 |                  34.574 |    1.278 |     0.201 | 0.007 |
| ESZ6         | split_RD |          5 |  71 |                2871.52  |    2.71  |     0.007 | 0.081 |
| NQZ6         | split_RD |          5 |  71 |                4438.05  |    2.817 |     0.005 | 0.059 |
| RTYZ6        | split_RD |          5 |  71 |                1786.07  |    1.866 |     0.062 | 0.042 |
| ZNZ6         | split_RD |          5 |  71 |                -492.331 |   -1.628 |     0.104 | 0.024 |
| ZBZ6         | split_RD |          5 |  71 |               -1268.68  |   -1.735 |     0.083 | 0.042 |
| ZTZ6         | split_RD |          5 |  71 |                 -91.106 |   -0.972 |     0.331 | 0.01  |
| ESZ6         | split_RD |         15 |  23 |               -4382.22  |   -1.649 |     0.099 | 0.122 |
| NQZ6         | split_RD |         15 |  23 |               -6854.48  |   -1.408 |     0.159 | 0.089 |
| RTYZ6        | split_RD |         15 |  23 |               -3359.02  |   -1.391 |     0.164 | 0.083 |
| ZNZ6         | split_RD |         15 |  23 |                2556.95  |    2.976 |     0.003 | 0.329 |
| ZBZ6         | split_RD |         15 |  23 |                5298.9   |    4.072 |     0     | 0.373 |
| ZTZ6         | split_RD |         15 |  23 |                 569.928 |    2.653 |     0.008 | 0.269 |
