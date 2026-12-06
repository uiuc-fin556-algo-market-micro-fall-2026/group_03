# Backtest summary: election_2024

## Does adding Kalshi help? (logistic model, test-set AUC)

AUC 0.5 = no information. `perm p` = share of 200 shuffled-label refits that beat the real AUC (small = unlikely to be luck). Labels overlap for horizons > 1 min, so treat p-values as optimistic.

| split                      | target   |   horizon_min |   AUC CME only |   AUC CME + Kalshi |   AUC CME + Kalshi prob changes only |   AUC CME + Kalshi activity only |   perm p (CME + Kalshi) |   n_test |
|:---------------------------|:---------|--------------:|---------------:|-------------------:|-------------------------------------:|---------------------------------:|------------------------:|---------:|
| night_first_to_second_half | ESZ4     |             1 |          0.472 |              0.503 |                                0.483 |                            0.501 |                   0.505 |      509 |
| night_first_to_second_half | ESZ4     |             5 |          0.435 |              0.481 |                                0.456 |                            0.463 |                   0.614 |      505 |
| night_first_to_second_half | ESZ4     |            15 |          0.388 |              0.482 |                                0.427 |                            0.537 |                   0.624 |      495 |
| night_first_to_second_half | NQZ4     |             1 |          0.506 |              0.507 |                                0.489 |                            0.508 |                   0.416 |      509 |
| night_first_to_second_half | NQZ4     |             5 |          0.52  |              0.564 |                                0.544 |                            0.562 |                   0.089 |      505 |
| night_first_to_second_half | NQZ4     |            15 |          0.574 |              0.584 |                                0.58  |                            0.598 |                   0.04  |      495 |
| night_first_to_second_half | RTYZ4    |             1 |          0.486 |              0.504 |                                0.493 |                            0.529 |                   0.545 |      509 |
| night_first_to_second_half | RTYZ4    |             5 |          0.464 |              0.517 |                                0.465 |                            0.532 |                   0.386 |      505 |
| night_first_to_second_half | RTYZ4    |            15 |          0.461 |              0.526 |                                0.499 |                            0.547 |                   0.297 |      495 |
| night_first_to_second_half | ZBZ4     |             1 |          0.528 |              0.533 |                                0.519 |                            0.56  |                   0.129 |      509 |
| night_first_to_second_half | ZBZ4     |             5 |          0.548 |              0.554 |                                0.539 |                            0.561 |                   0.05  |      505 |
| night_first_to_second_half | ZBZ4     |            15 |          0.52  |              0.517 |                                0.481 |                            0.572 |                   0.356 |      495 |
| night_first_to_second_half | ZNZ4     |             1 |          0.553 |              0.529 |                                0.552 |                            0.54  |                   0.119 |      509 |
| night_first_to_second_half | ZNZ4     |             5 |          0.525 |              0.505 |                                0.526 |                            0.517 |                   0.376 |      505 |
| night_first_to_second_half | ZNZ4     |            15 |          0.494 |              0.489 |                                0.492 |                            0.557 |                   0.604 |      495 |
| night_first_to_second_half | ZTZ4     |             1 |          0.559 |              0.533 |                                0.568 |                            0.527 |                   0.069 |      509 |
| night_first_to_second_half | ZTZ4     |             5 |          0.543 |              0.488 |                                0.558 |                            0.481 |                   0.653 |      505 |
| night_first_to_second_half | ZTZ4     |            15 |          0.517 |              0.434 |                                0.52  |                            0.444 |                   0.881 |      495 |
| pre_event_to_night         | ESZ4     |             1 |          0.503 |              0.481 |                                0.482 |                            0.49  |                   0.822 |      899 |
| pre_event_to_night         | ESZ4     |             5 |          0.519 |              0.465 |                                0.463 |                            0.455 |                   0.673 |      895 |
| pre_event_to_night         | ESZ4     |            15 |          0.569 |              0.46  |                                0.46  |                            0.546 |                   0.703 |      885 |
| pre_event_to_night         | NQZ4     |             1 |          0.507 |              0.481 |                                0.482 |                            0.505 |                   0.842 |      899 |
| pre_event_to_night         | NQZ4     |             5 |          0.505 |              0.476 |                                0.478 |                            0.442 |                   0.792 |      895 |
| pre_event_to_night         | NQZ4     |            15 |          0.545 |              0.461 |                                0.466 |                            0.507 |                   0.693 |      885 |
| pre_event_to_night         | RTYZ4    |             1 |          0.479 |              0.498 |                                0.508 |                            0.469 |                   0.594 |      899 |
| pre_event_to_night         | RTYZ4    |             5 |          0.445 |              0.477 |                                0.48  |                            0.433 |                   0.891 |      895 |
| pre_event_to_night         | RTYZ4    |            15 |          0.445 |              0.442 |                                0.444 |                            0.456 |                   0.941 |      885 |
| pre_event_to_night         | ZBZ4     |             1 |          0.524 |              0.501 |                                0.5   |                            0.53  |                   0.515 |      899 |
| pre_event_to_night         | ZBZ4     |             5 |          0.53  |              0.463 |                                0.455 |                            0.529 |                   0.941 |      895 |
| pre_event_to_night         | ZBZ4     |            15 |          0.528 |              0.44  |                                0.442 |                            0.56  |                   0.911 |      885 |
| pre_event_to_night         | ZNZ4     |             1 |          0.537 |              0.512 |                                0.516 |                            0.548 |                   0.178 |      899 |
| pre_event_to_night         | ZNZ4     |             5 |          0.534 |              0.468 |                                0.458 |                            0.553 |                   0.832 |      895 |
| pre_event_to_night         | ZNZ4     |            15 |          0.525 |              0.47  |                                0.468 |                            0.553 |                   0.822 |      885 |
| pre_event_to_night         | ZTZ4     |             1 |          0.57  |              0.511 |                                0.512 |                            0.568 |                   0.218 |      899 |
| pre_event_to_night         | ZTZ4     |             5 |          0.524 |              0.497 |                                0.497 |                            0.513 |                   0.574 |      895 |
| pre_event_to_night         | ZTZ4     |            15 |          0.527 |              0.48  |                                0.478 |                            0.542 |                   0.683 |      885 |

## Average over targets and horizons

| split                      | model                                    |   auc |   hit_rate |   net_ticks |
|:---------------------------|:-----------------------------------------|------:|-----------:|------------:|
| night_first_to_second_half | LightGBM, CME + Kalshi                   | 0.496 |      0.483 |    -413.417 |
| night_first_to_second_half | LightGBM, CME only                       | 0.495 |      0.505 |    -273.444 |
| night_first_to_second_half | baseline: always predict train up-share  | 0.5   |      0.542 |     -46.361 |
| night_first_to_second_half | logistic, CME + Kalshi                   | 0.514 |      0.479 |    -353.028 |
| night_first_to_second_half | logistic, CME + Kalshi activity only     | 0.53  |      0.504 |    -244.25  |
| night_first_to_second_half | logistic, CME + Kalshi prob changes only | 0.511 |      0.474 |    -352.222 |
| night_first_to_second_half | logistic, CME only                       | 0.505 |      0.531 |    -144.583 |
| pre_event_to_night         | LightGBM, CME + Kalshi                   | 0.519 |      0.536 |    -190.833 |
| pre_event_to_night         | LightGBM, CME only                       | 0.512 |      0.543 |     -78.444 |
| pre_event_to_night         | baseline: always predict train up-share  | 0.5   |      0.536 |    -263.861 |
| pre_event_to_night         | logistic, CME + Kalshi                   | 0.477 |      0.543 |      36.417 |
| pre_event_to_night         | logistic, CME + Kalshi activity only     | 0.511 |      0.511 |    -399.25  |
| pre_event_to_night         | logistic, CME + Kalshi prob changes only | 0.477 |      0.545 |      25.583 |
| pre_event_to_night         | logistic, CME only                       | 0.518 |      0.53  |     -76.556 |

## Lead-lag on election night

corr(change in pres_R, CME return L minutes later). L < 0: CME moved first; L > 0: Kalshi moved first.

|       |   peak lag (min) |   corr at peak |   corr at L=-1 |   corr at L=+1 |
|:------|-----------------:|---------------:|---------------:|---------------:|
| ESZ4  |              -10 |          0.095 |         -0.03  |         -0.005 |
| NQZ4  |              -10 |          0.071 |          0.002 |         -0.016 |
| RTYZ4 |              -14 |          0.083 |         -0.018 |         -0.005 |
| ZNZ4  |                1 |         -0.075 |          0.019 |         -0.075 |
| ZBZ4  |                1 |         -0.106 |         -0.022 |         -0.106 |
| ZTZ4  |               14 |          0.065 |         -0.003 |         -0.033 |

## Pricing regression (CME return on probability change, election night)

beta = bp move for a full 0 -> 1 move in the probability. HAC t-stats.

| instrument   | signal   |   step_min |   n |   beta_bp_per_unit_prob |   t_stat |   p_value |    r2 |
|:-------------|:---------|-----------:|----:|------------------------:|---------:|----------:|------:|
| ESZ4         | pres_R   |          1 | 929 |                   3.383 |    0.244 |     0.807 | 0     |
| NQZ4         | pres_R   |          1 | 929 |                  19.418 |    1.189 |     0.235 | 0.002 |
| RTYZ4        | pres_R   |          1 | 929 |                  20.451 |    0.551 |     0.581 | 0     |
| ZNZ4         | pres_R   |          1 | 929 |                 -10.94  |   -0.827 |     0.408 | 0.001 |
| ZBZ4         | pres_R   |          1 | 929 |                   2.232 |    0.083 |     0.934 | 0     |
| ZTZ4         | pres_R   |          1 | 929 |                  -1.197 |   -0.355 |     0.723 | 0     |
| ESZ4         | pres_R   |          5 | 185 |                  25.605 |    0.689 |     0.491 | 0.002 |
| NQZ4         | pres_R   |          5 | 185 |                  66.223 |    1.411 |     0.158 | 0.01  |
| RTYZ4        | pres_R   |          5 | 185 |                  49.301 |    0.506 |     0.613 | 0.001 |
| ZNZ4         | pres_R   |          5 | 185 |                 -61.152 |   -1.619 |     0.105 | 0.015 |
| ZBZ4         | pres_R   |          5 | 185 |                -147.933 |   -1.892 |     0.058 | 0.023 |
| ZTZ4         | pres_R   |          5 | 185 |                  -5.426 |   -0.568 |     0.57  | 0.002 |
| ESZ4         | pres_R   |         15 |  61 |                 103.672 |    3.24  |     0.001 | 0.047 |
| NQZ4         | pres_R   |         15 |  61 |                 163.826 |    2.932 |     0.003 | 0.091 |
| RTYZ4        | pres_R   |         15 |  61 |                 281.82  |    2.68  |     0.007 | 0.026 |
| ZNZ4         | pres_R   |         15 |  61 |                -101.249 |   -3.289 |     0.001 | 0.053 |
| ZBZ4         | pres_R   |         15 |  61 |                -227.16  |   -2.73  |     0.006 | 0.069 |
| ZTZ4         | pres_R   |         15 |  61 |                 -20.477 |   -1.484 |     0.138 | 0.036 |
| ESZ4         | senate_R |          1 | 929 |                  11.729 |    2.224 |     0.026 | 0.003 |
| NQZ4         | senate_R |          1 | 929 |                  14.689 |    2.198 |     0.028 | 0.004 |
| RTYZ4        | senate_R |          1 | 929 |                  26.142 |    1.202 |     0.229 | 0.002 |
| ZNZ4         | senate_R |          1 | 929 |                   0.104 |    0.02  |     0.984 | 0     |
| ZBZ4         | senate_R |          1 | 929 |                  -0.624 |   -0.055 |     0.956 | 0     |
| ZTZ4         | senate_R |          1 | 929 |                   0.117 |    0.075 |     0.94  | 0     |
| ESZ4         | senate_R |          5 | 185 |                 -20.002 |   -0.632 |     0.527 | 0.006 |
| NQZ4         | senate_R |          5 | 185 |                  -6.871 |   -0.211 |     0.833 | 0.001 |
| RTYZ4        | senate_R |          5 | 185 |                 -37.076 |   -0.524 |     0.6   | 0.002 |
| ZNZ4         | senate_R |          5 | 185 |                 -19.463 |   -0.876 |     0.381 | 0.007 |
| ZBZ4         | senate_R |          5 | 185 |                 -56.09  |   -1.314 |     0.189 | 0.015 |
| ZTZ4         | senate_R |          5 | 185 |                  -1.107 |   -0.207 |     0.836 | 0     |
| ESZ4         | senate_R |         15 |  61 |                 -22.357 |   -1.004 |     0.316 | 0.003 |
| NQZ4         | senate_R |         15 |  61 |                 -34.049 |   -1.068 |     0.285 | 0.006 |
| RTYZ4        | senate_R |         15 |  61 |                -125.902 |   -1.618 |     0.106 | 0.008 |
| ZNZ4         | senate_R |         15 |  61 |                 -10.012 |   -0.31  |     0.756 | 0.001 |
| ZBZ4         | senate_R |         15 |  61 |                 -71.37  |   -1.16  |     0.246 | 0.011 |
| ZTZ4         | senate_R |         15 |  61 |                  -4.86  |   -0.812 |     0.417 | 0.003 |
| ESZ4         | house_R  |          1 | 929 |                  -2.232 |   -0.878 |     0.38  | 0.001 |
| NQZ4         | house_R  |          1 | 929 |                  -2.235 |   -0.78  |     0.435 | 0.001 |
| RTYZ4        | house_R  |          1 | 929 |                  -8.109 |   -1.216 |     0.224 | 0.002 |
| ZNZ4         | house_R  |          1 | 929 |                   2.336 |    1.111 |     0.266 | 0.002 |
| ZBZ4         | house_R  |          1 | 929 |                   2.396 |    0.582 |     0.56  | 0.001 |
| ZTZ4         | house_R  |          1 | 929 |                   0.671 |    1.276 |     0.202 | 0.002 |
| ESZ4         | house_R  |          5 | 185 |                   2.774 |    0.353 |     0.724 | 0.001 |
| NQZ4         | house_R  |          5 | 185 |                   9.362 |    1.152 |     0.249 | 0.008 |
| RTYZ4        | house_R  |          5 | 185 |                   7.889 |    0.37  |     0.711 | 0.001 |
| ZNZ4         | house_R  |          5 | 185 |                  -5.097 |   -0.806 |     0.42  | 0.004 |
| ZBZ4         | house_R  |          5 | 185 |                  -9.359 |   -0.714 |     0.475 | 0.003 |
| ZTZ4         | house_R  |          5 | 185 |                  -0.866 |   -0.491 |     0.624 | 0.002 |
| ESZ4         | house_R  |         15 |  61 |                   4.292 |    0.313 |     0.754 | 0.001 |
| NQZ4         | house_R  |         15 |  61 |                  20.765 |    1.772 |     0.076 | 0.022 |
| RTYZ4        | house_R  |         15 |  61 |                 -35.444 |   -0.714 |     0.475 | 0.006 |
| ZNZ4         | house_R  |         15 |  61 |                 -24.117 |   -2.568 |     0.01  | 0.046 |
| ZBZ4         | house_R  |         15 |  61 |                 -55.697 |   -3.925 |     0     | 0.063 |
| ZTZ4         | house_R  |         15 |  61 |                  -7.004 |   -2.299 |     0.022 | 0.063 |
| ESZ4         | sweep_R  |          1 | 929 |                  -0.323 |   -0.235 |     0.814 | 0     |
| NQZ4         | sweep_R  |          1 | 929 |                   0.827 |    0.508 |     0.611 | 0     |
| RTYZ4        | sweep_R  |          1 | 929 |                  -4.51  |   -1.082 |     0.279 | 0.001 |
| ZNZ4         | sweep_R  |          1 | 929 |                   0.201 |    0.17  |     0.865 | 0     |
| ZBZ4         | sweep_R  |          1 | 929 |                  -2.455 |   -0.941 |     0.347 | 0.001 |
| ZTZ4         | sweep_R  |          1 | 929 |                   0.16  |    0.478 |     0.632 | 0     |
| ESZ4         | sweep_R  |          5 | 185 |                   3.979 |    0.492 |     0.623 | 0.001 |
| NQZ4         | sweep_R  |          5 | 185 |                  13.955 |    1.171 |     0.242 | 0.011 |
| RTYZ4        | sweep_R  |          5 | 185 |                  11.682 |    0.578 |     0.563 | 0.001 |
| ZNZ4         | sweep_R  |          5 | 185 |                   2.815 |    0.297 |     0.767 | 0.001 |
| ZBZ4         | sweep_R  |          5 | 185 |                   0.906 |    0.046 |     0.963 | 0     |
| ZTZ4         | sweep_R  |          5 | 185 |                  -0.165 |   -0.076 |     0.939 | 0     |
| ESZ4         | sweep_R  |         15 |  61 |                   5.687 |    0.272 |     0.786 | 0.001 |
| NQZ4         | sweep_R  |         15 |  61 |                  14.786 |    0.663 |     0.507 | 0.007 |
| RTYZ4        | sweep_R  |         15 |  61 |                  11.415 |    0.189 |     0.85  | 0     |
| ZNZ4         | sweep_R  |         15 |  61 |                  21.455 |    1.248 |     0.212 | 0.021 |
| ZBZ4         | sweep_R  |         15 |  61 |                  17.183 |    0.505 |     0.613 | 0.004 |
| ZTZ4         | sweep_R  |         15 |  61 |                   5.185 |    1.136 |     0.256 | 0.02  |
| ESZ4         | sweep_D  |          1 | 929 |                  -2.538 |   -0.485 |     0.628 | 0     |
| NQZ4         | sweep_D  |          1 | 929 |                  -0.133 |   -0.024 |     0.981 | 0     |
| RTYZ4        | sweep_D  |          1 | 929 |                   4.816 |    0.375 |     0.707 | 0     |
| ZNZ4         | sweep_D  |          1 | 929 |                  -1.54  |   -0.264 |     0.792 | 0     |
| ZBZ4         | sweep_D  |          1 | 929 |                   6.066 |    0.543 |     0.587 | 0     |
| ZTZ4         | sweep_D  |          1 | 929 |                   0.57  |    0.436 |     0.663 | 0     |
| ESZ4         | sweep_D  |          5 | 185 |                 -18.216 |   -1.166 |     0.244 | 0.002 |
| NQZ4         | sweep_D  |          5 | 185 |                  -5.736 |   -0.339 |     0.735 | 0     |
| RTYZ4        | sweep_D  |          5 | 185 |                  -9.671 |   -0.303 |     0.762 | 0     |
| ZNZ4         | sweep_D  |          5 | 185 |                   9.584 |    0.322 |     0.747 | 0.001 |
| ZBZ4         | sweep_D  |          5 | 185 |                  47.899 |    0.776 |     0.438 | 0.006 |
| ZTZ4         | sweep_D  |          5 | 185 |                   4.782 |    0.634 |     0.526 | 0.003 |
| ESZ4         | sweep_D  |         15 |  61 |                 -41.772 |   -0.927 |     0.354 | 0.009 |
| NQZ4         | sweep_D  |         15 |  61 |                  -1.193 |   -0.018 |     0.986 | 0     |
| RTYZ4        | sweep_D  |         15 |  61 |                 -23.627 |   -0.188 |     0.851 | 0     |
| ZNZ4         | sweep_D  |         15 |  61 |                  66.47  |    1.091 |     0.275 | 0.026 |
| ZBZ4         | sweep_D  |         15 |  61 |                 190.548 |    1.658 |     0.097 | 0.056 |
| ZTZ4         | sweep_D  |         15 |  61 |                  12.759 |    0.741 |     0.459 | 0.016 |
