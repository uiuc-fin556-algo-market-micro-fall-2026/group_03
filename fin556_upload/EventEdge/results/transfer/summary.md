# Strategy 3: do the election news rules transfer to other news?

Frozen parameters chosen on the 2024 election: S4 {'k': 1, 'c': 0.5, 'H': 5, 'mode': 1}; S5 {'k': 3, 'c': 0.5, 'H1': 3, 'H2': 10}. No refitting. Fee profile `retail_ibkr`, 1 contract per trade. The 2024 election row is in-sample.

| rule                | event         |   trades |   net_usd |   win_rate |   mean_usd |   t_stat |   worst_usd |
|:--------------------|:--------------|---------:|----------:|-----------:|-----------:|---------:|------------:|
| S4 news reaction    | election_2024 |       34 |   2182.05 |       0.56 |      64.18 |     1.76 |     -329.5  |
| S4 news reaction    | iran_2025     |      109 |  -7834    |       0.24 |     -71.87 |    -4.67 |     -834.5  |
| S4 news reaction    | midterms_2026 |       28 |   6549.27 |       0.64 |     233.9  |     3.23 |      -65.98 |
| S4 news reaction    | tariffs_2025  |       20 | -37258.7  |       0.3  |   -1862.93 |    -2.67 |    -9234.5  |
| S5 follow-then-fade | election_2024 |       74 |   4733.97 |       0.49 |      63.97 |     2.48 |     -484.5  |
| S5 follow-then-fade | iran_2025     |      204 |  -1737.66 |       0.33 |      -8.52 |    -0.75 |     -764.5  |
| S5 follow-then-fade | midterms_2026 |       64 |  20271.9  |       0.69 |     316.75 |     4.1  |     -159.73 |
| S5 follow-then-fade | tariffs_2025  |       34 |   7035.48 |       0.65 |     206.93 |     0.42 |    -6664.5  |

## Net USD by instrument

| rule                | event         |     ES |     NQ |   RTY |   ZB |   ZN |   ZT |
|:--------------------|:--------------|-------:|-------:|------:|-----:|-----:|-----:|
| S4 news reaction    | election_2024 |    744 |   1037 |   472 |   69 | -161 |   21 |
| S4 news reaction    | iran_2025     |  -2628 |  -2761 | -1174 | -660 | -428 | -183 |
| S4 news reaction    | midterms_2026 |   2773 |   3137 |   627 |  108 | -107 |   11 |
| S4 news reaction    | tariffs_2025  | -16380 | -17414 | -5124 | 1302 |  346 |   11 |
| S5 follow-then-fade | election_2024 |   2074 |   1714 |  1352 | -236 | -181 |   10 |
| S5 follow-then-fade | iran_2025     |   -538 |    699 |  -507 | -750 | -283 | -358 |
| S5 follow-then-fade | midterms_2026 |   4842 |  13606 |  1725 |  -66 |   92 |   73 |
| S5 follow-then-fade | tariffs_2025  |   2514 |   3189 |  -168 |  823 |  346 |  332 |

Every trade: `transfer_trades.csv`.
