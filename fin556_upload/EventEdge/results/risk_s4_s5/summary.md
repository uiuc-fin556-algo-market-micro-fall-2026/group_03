# Risk of S4 and S5 (out of sample), by fee profile

One contract per trade. Fee profiles (per contract, per side): `flat_2.5` = $1.25 everywhere (the original assumption); `none`; `retail_ibkr` = IBKR $0.85 + CME/CBOT non-member exchange fee + NFA $0.02 (ES/NQ/RTY $2.25, ZN $1.67, ZB $1.74, ZT $1.52). Spread cost (>= 1 tick per round trip) is in every profile.
Return on peak notional = net P&L / largest gross notional held at one time (margin is broker-specific and not assumed). Annualised Sharpe is not meaningful for single events of a few hours; `sharpe_per_trade` = mean / std of trade P&L.

| strategy                                                               | fee_profile   |   n_trades |   net_usd |   gross_usd |   fees_usd |   win_rate |   mean_usd |   median_usd |   t_stat |   sharpe_per_trade |   profit_factor |   best_usd |   worst_usd |   top3_share |   net_without_top3 |   max_drawdown_usd |   max_open_positions |   peak_notional_usd |   return_on_peak_notional_pct |
|:-----------------------------------------------------------------------|:--------------|-----------:|----------:|------------:|-----------:|-----------:|-----------:|-------------:|---------:|-------------------:|----------------:|-----------:|------------:|-------------:|-------------------:|-------------------:|---------------------:|--------------------:|------------------------------:|
| S4 news reaction, 2026 night (params from 2024)                        | none          |         28 |   6659.69 |     6659.69 |       0    |      0.643 |    237.846 |        43.75 |    3.283 |              0.62  |          30.394 |     1437.5 |      -62.5  |        0.503 |            3307.19 |             78.125 |                    6 |         1.50613e+06 |                         0.442 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          |         64 |  20520.6  |    20520.6  |       0    |      0.688 |    320.635 |        62.5  |    4.151 |              0.519 |          37.021 |     3000   |     -156.25 |        0.363 |           13075.6  |            156.25  |                    6 |         1.50789e+06 |                         1.361 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          |        267 |   4301.56 |     4301.56 |       0    |      0.464 |     16.111 |         0    |    0.317 |              0.019 |           1.072 |     3360   |    -3880    |        2.227 |           -5278.44 |          28465.9   |                   12 |         3.12092e+06 |                         0.138 |
| S4 news reaction, 2026 night (params from 2024)                        | flat_2.5      |         28 |   6589.69 |     6659.69 |      70    |      0.643 |    235.346 |        41.25 |    3.249 |              0.614 |          27.195 |     1435   |      -65    |        0.508 |            3244.69 |             88.125 |                    6 |         1.50613e+06 |                         0.438 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      |         64 |  20360.6  |    20520.6  |     160    |      0.688 |    318.135 |        60    |    4.118 |              0.515 |          33.856 |     2997.5 |     -158.75 |        0.365 |           12923.1  |            158.75  |                    6 |         1.50789e+06 |                         1.35  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      |        267 |   3634.06 |     4301.56 |     667.5  |      0.464 |     13.611 |        -2.5  |    0.268 |              0.016 |           1.061 |     3357.5 |    -3882.5  |        2.634 |           -5938.44 |          28738.4   |                   12 |         3.12092e+06 |                         0.116 |
| S4 news reaction, 2026 night (params from 2024)                        | retail_ibkr   |         28 |   6549.27 |     6659.69 |     110.42 |      0.643 |    233.902 |        39.25 |    3.232 |              0.611 |          26.099 |     1433   |      -65.98 |        0.51  |            3210.27 |             91.465 |                    6 |         1.50613e+06 |                         0.435 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   |         64 |  20271.9  |    20520.6  |     248.68 |      0.688 |    316.749 |        58.51 |    4.103 |              0.513 |          32.724 |     2995.5 |     -159.73 |        0.367 |           12840.4  |            159.73  |                    6 |         1.50789e+06 |                         1.344 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   |        267 |   3250.04 |     4301.56 |    1051.52 |      0.464 |     12.172 |        -3.34 |    0.24  |              0.015 |           1.054 |     3355.5 |    -3884.5  |        2.943 |           -6316.46 |          28901.8   |                   12 |         3.12092e+06 |                         0.104 |

## By instrument

| strategy                                                               | fee_profile   | instrument   |   n |   net_usd |   win_rate |
|:-----------------------------------------------------------------------|:--------------|:-------------|----:|----------:|-----------:|
| S4 news reaction, 2026 night (params from 2024)                        | none          | ES           |   6 |   2800    |       1    |
| S4 news reaction, 2026 night (params from 2024)                        | none          | NQ           |   4 |   3155    |       1    |
| S4 news reaction, 2026 night (params from 2024)                        | none          | RTY          |   5 |    650    |       0.8  |
| S4 news reaction, 2026 night (params from 2024)                        | none          | ZB           |   5 |    125    |       0.4  |
| S4 news reaction, 2026 night (params from 2024)                        | none          | ZN           |   4 |    -93.75 |       0    |
| S4 news reaction, 2026 night (params from 2024)                        | none          | ZT           |   4 |     23.44 |       0.5  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          | ES           |  10 |   4887.5  |       0.9  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          | NQ           |  12 |  13660    |       0.83 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          | RTY          |  10 |   1770    |       1    |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          | ZB           |  10 |    -31.25 |       0.4  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          | ZN           |  10 |    125    |       0.5  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          | ZT           |  12 |    109.38 |       0.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | ES           |  46 |    225    |       0.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | NQ           |  50 |   8165    |       0.52 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | RTY          |  47 |  -3190    |       0.47 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | ZB           |  44 |   -468.75 |       0.43 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | ZN           |  39 |   -515.62 |       0.41 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | ZT           |  41 |     85.94 |       0.44 |
| S4 news reaction, 2026 night (params from 2024)                        | flat_2.5      | ES           |   6 |   2785    |       1    |
| S4 news reaction, 2026 night (params from 2024)                        | flat_2.5      | NQ           |   4 |   3145    |       1    |
| S4 news reaction, 2026 night (params from 2024)                        | flat_2.5      | RTY          |   5 |    637.5  |       0.8  |
| S4 news reaction, 2026 night (params from 2024)                        | flat_2.5      | ZB           |   5 |    112.5  |       0.4  |
| S4 news reaction, 2026 night (params from 2024)                        | flat_2.5      | ZN           |   4 |   -103.75 |       0    |
| S4 news reaction, 2026 night (params from 2024)                        | flat_2.5      | ZT           |   4 |     13.44 |       0.5  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      | ES           |  10 |   4862.5  |       0.9  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      | NQ           |  12 |  13630    |       0.83 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      | RTY          |  10 |   1745    |       1    |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      | ZB           |  10 |    -56.25 |       0.4  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      | ZN           |  10 |    100    |       0.5  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      | ZT           |  12 |     79.38 |       0.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | ES           |  46 |    110    |       0.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | NQ           |  50 |   8040    |       0.52 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | RTY          |  47 |  -3307.5  |       0.47 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | ZB           |  44 |   -578.75 |       0.43 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | ZN           |  39 |   -613.12 |       0.41 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | ZT           |  41 |    -16.56 |       0.44 |
| S4 news reaction, 2026 night (params from 2024)                        | retail_ibkr   | ES           |   6 |   2773    |       1    |
| S4 news reaction, 2026 night (params from 2024)                        | retail_ibkr   | NQ           |   4 |   3137    |       1    |
| S4 news reaction, 2026 night (params from 2024)                        | retail_ibkr   | RTY          |   5 |    627.5  |       0.8  |
| S4 news reaction, 2026 night (params from 2024)                        | retail_ibkr   | ZB           |   5 |    107.6  |       0.4  |
| S4 news reaction, 2026 night (params from 2024)                        | retail_ibkr   | ZN           |   4 |   -107.11 |       0    |
| S4 news reaction, 2026 night (params from 2024)                        | retail_ibkr   | ZT           |   4 |     11.28 |       0.5  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   | ES           |  10 |   4842.5  |       0.9  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   | NQ           |  12 |  13606    |       0.83 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   | RTY          |  10 |   1725    |       1    |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   | ZB           |  10 |    -66.05 |       0.4  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   | ZN           |  10 |     91.6  |       0.5  |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   | ZT           |  12 |     72.9  |       0.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | ES           |  46 |     18    |       0.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | NQ           |  50 |   7940    |       0.52 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | RTY          |  47 |  -3401.5  |       0.47 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | ZB           |  44 |   -621.87 |       0.43 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | ZN           |  39 |   -645.89 |       0.41 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | ZT           |  41 |    -38.7  |       0.44 |

## By event (S5)

| strategy                                                               | fee_profile   | event           |   n |   net_usd |   worst_usd |
|:-----------------------------------------------------------------------|:--------------|:----------------|----:|----------:|------------:|
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | none          | midterms_2026   |  64 |  20520.6  |     -156.25 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2025-06-18 |   7 |   -140    |     -535    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2025-07-30 |   9 |  -1961.25 |     -620    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2025-09-17 |  20 |  -2807.5  |    -3210    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2025-10-29 |  20 | -11098.1  |    -2500    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2025-12-10 |  22 |  -5296.56 |    -3880    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2026-01-28 |  22 |  -4424.06 |     -925    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2026-03-18 |  10 |  -2675.94 |     -690    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2026-04-29 |  24 |   4874.06 |     -335    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2026-06-17 |  24 |  14960.3  |     -805    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2026-07-29 |  24 | -12387.8  |    -3510    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2026-09-16 |  11 |   5220.31 |     -245    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | fomc_2026-10-28 |  10 |   -482.5  |     -685    |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | none          | midterms_2026   |  64 |  20520.6  |     -156.25 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | flat_2.5      | midterms_2026   |  64 |  20360.6  |     -158.75 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2025-06-18 |   7 |   -157.5  |     -537.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2025-07-30 |   9 |  -1983.75 |     -622.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2025-09-17 |  20 |  -2857.5  |    -3212.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2025-10-29 |  20 | -11148.1  |    -2502.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2025-12-10 |  22 |  -5351.56 |    -3882.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2026-01-28 |  22 |  -4479.06 |     -927.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2026-03-18 |  10 |  -2700.94 |     -692.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2026-04-29 |  24 |   4814.06 |     -337.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2026-06-17 |  24 |  14900.3  |     -807.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2026-07-29 |  24 | -12447.8  |    -3512.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2026-09-16 |  11 |   5192.81 |     -247.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | fomc_2026-10-28 |  10 |   -507.5  |     -687.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | flat_2.5      | midterms_2026   |  64 |  20360.6  |     -158.75 |
| S5 follow-then-fade, 2026 midterms (params from 2024)                  | retail_ibkr   | midterms_2026   |  64 |  20271.9  |     -159.73 |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2025-06-18 |   7 |   -169.02 |     -539.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2025-07-30 |   9 |  -1998.11 |     -624.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2025-09-17 |  20 |  -2888.18 |    -3214.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2025-10-29 |  20 | -11175.9  |    -2504.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2025-12-10 |  22 |  -5383.92 |    -3884.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2026-01-28 |  22 |  -4511.42 |     -929.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2026-03-18 |  10 |  -2715.84 |     -694.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2026-04-29 |  24 |   4780.62 |     -339.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2026-06-17 |  24 |  14866.9  |     -809.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2026-07-29 |  24 | -12481.2  |    -3514.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2026-09-16 |  11 |   5177.07 |     -249.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | fomc_2026-10-28 |  10 |   -522.84 |     -689.5  |
| S5 follow-then-fade, all 13 out-of-sample events (same-type selection) | retail_ibkr   | midterms_2026   |  64 |  20271.9  |     -159.73 |

Plot: `equity_curves.png`.
