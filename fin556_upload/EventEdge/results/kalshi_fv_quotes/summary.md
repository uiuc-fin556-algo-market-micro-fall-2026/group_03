# Strategy 1 v2: Kalshi daily S&P 500 ranges vs ES fair value, at real bid/ask

Quotes: Kalshi 1-minute candlesticks (best YES bid/ask in force at each decision time; every listed market). Buy YES at the ask, buy NO at 1 - bid, hold to settlement, 1 contract. Taker fee 0.07 x P x (1-P) (Kalshi rounds the fee up to the cent per ORDER, so single-contract orders pay more; quoted per contract for orders of ~100). Fitted k = 0.9, chosen theta = 0.1 on train months [1, 2, 3, 4, 5, 6]; test months [7, 8, 9, 10, 11, 12].

## Forecast accuracy: ES fair value vs Kalshi quote mid

| split   |     n |   median_spread |   brier_mid |   brier_fair |   logloss_mid |   logloss_fair |
|:--------|------:|----------------:|------------:|-------------:|--------------:|---------------:|
| test    | 34627 |            0.03 |      0.0206 |       0.0197 |        0.077  |         0.0639 |
| train   | 26037 |            0.02 |      0.0237 |       0.0229 |        0.0854 |         0.0769 |

## Results ($ per contract)

| rule                                                | split   |   trades |   days |   win_rate |   pnl_per_contract |   total_pnl |   t_stat |   daily_sharpe_ann |   max_drawdown |   avg_price_paid |   share_buy_no |
|:----------------------------------------------------|:--------|---------:|-------:|-----------:|-------------------:|------------:|---------:|-------------------:|---------------:|-----------------:|---------------:|
| fair value from ES, taker at bid/ask                | train   |      110 |     64 |     0.6091 |             0.0476 |      5.2391 |   1.0978 |             1.8613 |         4.5476 |           0.5465 |         0.3818 |
| same, no fee                                        | train   |      110 |     64 |     0.6091 |             0.0626 |      6.89   |   1.4448 |             2.4491 |         4.12   |           0.5465 |         0.3818 |
| same, fee rate 0.035                                | train   |      110 |     64 |     0.6091 |             0.0551 |      6.0646 |   1.2712 |             2.1551 |         4.3338 |           0.5465 |         0.3818 |
| same, spread <= 0.03 only                           | train   |       27 |     20 |     0.6667 |             0.0198 |      0.5338 |   0.2382 |             0.6823 |         1.8936 |           0.6344 |         0.5185 |
| same, theta 0.05                                    | train   |      241 |     86 |     0.5851 |            -0.017  |     -4.1036 |  -0.6022 |            -0.9577 |         7.5203 |           0.5889 |         0.5602 |
| same, theta 0.2                                     | train   |       16 |     13 |     0.625  |             0.0564 |      0.9025 |   0.4006 |             1.4816 |         2.3185 |           0.5525 |         0.25   |
| fade longshots at the bid (ask <= 0.1, 180 min out) | train   |      267 |     80 |     0.9738 |             0.0021 |      0.5667 |   0.2185 |             0.4279 |         1.7899 |           0.9696 |         1      |
| fair value from ES, taker at bid/ask                | test    |      178 |     97 |     0.5562 |            -0.0174 |     -3.0918 |  -0.4893 |            -0.7365 |         7.356  |           0.5579 |         0.7303 |
| same, no fee                                        | test    |      178 |     97 |     0.5562 |            -0.0017 |     -0.31   |  -0.0491 |            -0.0737 |         6.32   |           0.5579 |         0.7303 |
| same, fee rate 0.035                                | test    |      178 |     97 |     0.5562 |            -0.0096 |     -1.7009 |  -0.2692 |            -0.4047 |         6.838  |           0.5579 |         0.7303 |
| same, spread <= 0.03 only                           | test    |       28 |     23 |     0.5357 |             0.045  |      1.2612 |   0.6176 |             1.8908 |         1.3318 |           0.4782 |         0.6071 |
| same, theta 0.05                                    | test    |      326 |    116 |     0.5644 |            -0.0038 |     -1.2421 |  -0.1542 |            -0.2182 |         7.9634 |           0.5547 |         0.6564 |
| same, theta 0.2                                     | test    |       40 |     29 |     0.525  |             0.0138 |      0.5527 |   0.1812 |             0.5037 |         3.4115 |           0.4955 |         0.525  |
| fade longshots at the bid (ask <= 0.1, 180 min out) | test    |      191 |     99 |     0.9581 |            -0.0163 |     -3.1223 |  -1.1381 |            -1.8389 |         4.2956 |           0.9726 |         1      |
| fair value from ES 10 min stale                     | train   |      197 |     79 |     0.5533 |             0.0291 |      5.7361 |   0.8652 |             1.2757 |         6.0277 |           0.5102 |         0.4822 |
| fair value from ES 10 min stale                     | test    |      264 |    114 |     0.5189 |            -0.0081 |     -2.1375 |  -0.2784 |            -0.404  |         5.393  |           0.5124 |         0.678  |

Test mean P&L per contract, 95% CI from a day-level bootstrap: [-0.0923, 0.0517].

## Test months by minutes before close

|   tau |   size |    mean |     sum |
|------:|-------:|--------:|--------:|
|    15 |     18 |  0.2594 |  4.6694 |
|    30 |      5 | -0.199  | -0.9949 |
|    45 |      7 | -0.3532 | -2.4724 |
|    60 |     15 | -0.0357 | -0.535  |
|    90 |     10 | -0.2375 | -2.3752 |
|   120 |     14 | -0.0808 | -1.1317 |
|   180 |     12 | -0.2521 | -3.0254 |
|   240 |     26 | -0.0149 | -0.3872 |
|   300 |     56 |  0.0342 |  1.9161 |
|   360 |     15 |  0.083  |  1.2446 |

## Test months by direction (1 = buy YES, -1 = buy NO)

|   dir |   size |    mean |     sum |
|------:|-------:|--------:|--------:|
|    -1 |    130 | -0.0262 | -3.4073 |
|     1 |     48 |  0.0066 |  0.3156 |

## Threshold tuning (train)

|   theta |   trades |   days |   win_rate |   pnl_per_contract |   total_pnl |   t_stat |   daily_sharpe_ann |   max_drawdown |   avg_price_paid |   share_buy_no |
|--------:|---------:|-------:|-----------:|-------------------:|------------:|---------:|-------------------:|---------------:|-----------------:|---------------:|
|    0.03 |      329 |     88 |     0.5775 |            -0.021  |     -6.9149 |  -0.9323 |            -1.4937 |        10.0256 |           0.5867 |         0.5927 |
|    0.05 |      241 |     86 |     0.5851 |            -0.017  |     -4.1036 |  -0.6022 |            -0.9577 |         7.5203 |           0.5889 |         0.5602 |
|    0.08 |      148 |     73 |     0.5676 |            -0.0041 |     -0.6107 |  -0.1067 |            -0.1632 |         7.2172 |           0.557  |         0.4459 |
|    0.1  |      110 |     64 |     0.6091 |             0.0476 |      5.2391 |   1.0978 |             1.8613 |         4.5476 |           0.5465 |         0.3818 |
|    0.15 |       43 |     29 |     0.5814 |             0.0248 |      1.0661 |   0.344  |             0.8459 |         3.3198 |           0.5412 |         0.2791 |
|    0.2  |       16 |     13 |     0.625  |             0.0564 |      0.9025 |   0.4006 |             1.4816 |         2.3185 |           0.5525 |         0.25   |

Every trade: `trades.csv`. Plot: `kalshi_fv_quotes.png`.
