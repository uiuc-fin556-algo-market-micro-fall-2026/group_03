# Strategy 1 v3: maker quotes on Kalshi daily S&P ranges around the ES fair value

At each decision time rest a YES bid at min(bid + 1c, fair - theta) and a YES offer at max(ask - 1c, fair + theta) for 30 minutes; first fill per market, held to settlement, 1 contract. Conservative fill: a Kalshi trade strictly through our price. Maker fee 0.0175 x P x (1-P). k = 0.9; theta chosen on train months [1, 2, 3, 4, 5, 6] = 0.05; test months [7, 8, 9, 10, 11, 12].

## Results ($ per contract)

| rule                                                                     | split   |   trades |   days |   win_rate |   pnl_per_contract |   total_pnl |   t_stat |   daily_sharpe_ann |   max_drawdown |   avg_price_paid |   share_buy_no |
|:-------------------------------------------------------------------------|:--------|---------:|-------:|-----------:|-------------------:|------------:|---------:|-------------------:|---------------:|-----------------:|---------------:|
| maker around ES fair value (theta 0.05, live 30 min), conservative fills | train   |      416 |     88 |     0.6346 |             0.0012 |      0.5191 |   0.0652 |             0.1142 |         7.3054 |           0.6307 |         0.7308 |
| same, optimistic fills (trade at our price)                              | train   |      452 |     88 |     0.6438 |             0.0081 |      3.6535 |   0.4526 |             0.7828 |         7.2881 |           0.6331 |         0.7279 |
| same, no maker fee                                                       | train   |      416 |     88 |     0.6346 |             0.0039 |      1.64   |   0.2061 |             0.3604 |         6.98   |           0.6307 |         0.7308 |
| same, taker fee rate on fills                                            | train   |      416 |     88 |     0.6346 |            -0.0068 |     -2.8435 |  -0.3571 |            -0.6277 |         8.2816 |           0.6307 |         0.7308 |
| control: same quotes around the Kalshi MID (no ES)                       | train   |      413 |     88 |     0.5424 |            -0.0136 |     -5.6371 |  -0.7229 |            -1.2112 |        10.524  |           0.5533 |         0.6271 |
| maker around ES fair value (theta 0.05, live 30 min), conservative fills | test    |      416 |    118 |     0.5457 |            -0.0414 |    -17.2105 |  -1.949  |            -3.5161 |        19.1126 |           0.584  |         0.75   |
| same, optimistic fills (trade at our price)                              | test    |      440 |    118 |     0.5477 |            -0.0357 |    -15.689  |  -1.7614 |            -3.1712 |        17.3307 |           0.5804 |         0.7386 |
| same, no maker fee                                                       | test    |      416 |    118 |     0.5457 |            -0.0383 |    -15.93   |  -1.804  |            -3.2516 |        17.93   |           0.584  |         0.75   |
| same, taker fee rate on fills                                            | test    |      416 |    118 |     0.5457 |            -0.0506 |    -21.0522 |  -2.3838 |            -4.3117 |        22.6603 |           0.584  |         0.75   |
| control: same quotes around the Kalshi MID (no ES)                       | test    |      408 |    118 |     0.5025 |            -0.0647 |    -26.4115 |  -3.0381 |            -5.3063 |        25.7405 |           0.564  |         0.6936 |

Test mean P&L per contract, 95% CI from a day-level bootstrap: [-0.0759, -0.0096].

## Tuning (train)

|   theta |   trades |   days |   win_rate |   pnl_per_contract |   total_pnl |   t_stat |   daily_sharpe_ann |   max_drawdown |   avg_price_paid |   share_buy_no |
|--------:|---------:|-------:|-----------:|-------------------:|------------:|---------:|-------------------:|---------------:|-----------------:|---------------:|
|    0    |      592 |     89 |     0.6385 |            -0.0239 |    -14.1264 |  -1.7153 |            -3.226  |        15.2589 |           0.6604 |         0.7179 |
|    0.01 |      540 |     88 |     0.6222 |            -0.0274 |    -14.7947 |  -1.8035 |            -3.4506 |        15.9081 |           0.6475 |         0.7111 |
|    0.02 |      500 |     88 |     0.628  |            -0.0205 |    -10.2287 |  -1.2538 |            -2.2955 |        11.426  |           0.6462 |         0.716  |
|    0.03 |      475 |     88 |     0.6505 |            -0.0079 |     -3.7527 |  -0.4601 |            -0.8204 |         7.971  |           0.656  |         0.7432 |
|    0.05 |      416 |     88 |     0.6346 |             0.0012 |      0.5191 |   0.0652 |             0.1142 |         7.3054 |           0.6307 |         0.7308 |
|    0.08 |      355 |     88 |     0.5775 |            -0.0198 |     -7.0285 |  -0.9087 |            -1.5467 |         8.2017 |           0.5943 |         0.6986 |

Every fill: `trades.csv`. Plot: `kalshi_fv_maker.png`.
