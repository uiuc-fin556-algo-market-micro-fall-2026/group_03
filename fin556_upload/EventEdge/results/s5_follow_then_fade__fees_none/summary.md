# S5 follow-then-fade: rolling test across events

Events (17): election_2024 (11 news), fomc_2025-01-29 (2 news), fomc_2025-03-19 (2 news), fomc_2025-05-07 (2 news), fomc_2025-06-18 (2 news), fomc_2025-07-30 (2 news), fomc_2025-09-17 (2 news), fomc_2025-10-29 (2 news), fomc_2025-12-10 (2 news), fomc_2026-01-28 (2 news), fomc_2026-03-18 (2 news), fomc_2026-04-29 (2 news), fomc_2026-06-17 (2 news), fomc_2026-07-29 (2 news), fomc_2026-09-16 (2 news), fomc_2026-10-28 (2 news), midterms_2026 (8 news)

Each event is traded with parameters chosen ONLY on the events before it. P&L per 1 contract of each of ES, NQ, RTY, ZN, ZB, ZT; costs >= 1 tick per round trip per leg + $2.5.

## Out-of-sample totals

| selection             |   events |   trades |   net_usd |   events_positive |
|:----------------------|---------:|---------:|----------:|------------------:|
| all_past_events       |       14 |      174 | -14812.8  |                 3 |
| same_type_past_events |       13 |      267 |   4301.56 |                 4 |

## Out-of-sample, event by event

| selection             | event           | event_type   |   n_past | params                                 |   calib_t |   n_trades |    net_usd |   win_rate |   avg_net_usd |
|:----------------------|:----------------|:-------------|---------:|:---------------------------------------|----------:|-----------:|-----------:|-----------:|--------------:|
| all_past_events       | fomc_2025-05-07 | fomc         |        3 | {"k": 1, "c": 0.5, "H1": 3, "H2": 0}   |     2.738 |          7 |  -1473.12  |      0.143 |      -210.446 |
| all_past_events       | fomc_2025-06-18 | fomc         |        4 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.215 |          7 |   -140     |      0.286 |       -20     |
| all_past_events       | fomc_2025-07-30 | fomc         |        5 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.103 |          9 |  -1961.25  |      0     |      -217.917 |
| all_past_events       | fomc_2025-09-17 | fomc         |        6 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     1.504 |         10 |   -854.688 |      0.5   |       -85.469 |
| all_past_events       | fomc_2025-10-29 | fomc         |        7 | {"k": 5, "c": 1.0, "H1": 10, "H2": 30} |     1.48  |         20 | -11098.1   |      0.2   |      -554.906 |
| all_past_events       | fomc_2025-12-10 | fomc         |        8 | {"k": 3, "c": 0.0, "H1": 0, "H2": 30}  |     1.866 |         12 |  -7286.56  |      0.083 |      -607.214 |
| all_past_events       | fomc_2026-01-28 | fomc         |        9 | {"k": 3, "c": 0.0, "H1": 0, "H2": 30}  |     1.039 |         10 |   -726.25  |      0.4   |       -72.625 |
| all_past_events       | fomc_2026-03-18 | fomc         |       10 | {"k": 3, "c": 0.0, "H1": 0, "H2": 10}  |     1.032 |         12 |   -493.125 |      0.25  |       -41.094 |
| all_past_events       | fomc_2026-04-29 | fomc         |       11 | {"k": 3, "c": 0.0, "H1": 0, "H2": 10}  |     0.968 |         11 |   -606.563 |      0.455 |       -55.142 |
| all_past_events       | fomc_2026-06-17 | fomc         |       12 | {"k": 1, "c": 1.0, "H1": 10, "H2": 30} |     1.044 |         12 |   6524.69  |      0.75  |       543.724 |
| all_past_events       | fomc_2026-07-29 | fomc         |       13 | {"k": 1, "c": 0.0, "H1": 3, "H2": 0}   |     1.869 |         11 |  -2690.94  |      0     |      -244.631 |
| all_past_events       | fomc_2026-09-16 | fomc         |       14 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     1.953 |         11 |   5220.31  |      0.727 |       474.574 |
| all_past_events       | fomc_2026-10-28 | fomc         |       15 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     2.338 |         10 |   -482.5   |      0.3   |       -48.25  |
| all_past_events       | midterms_2026   | election     |       16 | {"k": 3, "c": 0.5, "H1": 0, "H2": 10}  |     2.437 |         32 |   1255.31  |      0.469 |        39.229 |
| same_type_past_events | fomc_2025-06-18 | fomc         |        3 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     3.206 |          7 |   -140     |      0.286 |       -20     |
| same_type_past_events | fomc_2025-07-30 | fomc         |        4 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.915 |          9 |  -1961.25  |      0     |      -217.917 |
| same_type_past_events | fomc_2025-09-17 | fomc         |        5 | {"k": 5, "c": 1.0, "H1": 10, "H2": 10} |     2.429 |         20 |  -2807.5   |      0.5   |      -140.375 |
| same_type_past_events | fomc_2025-10-29 | fomc         |        6 | {"k": 5, "c": 1.0, "H1": 10, "H2": 30} |     2.291 |         20 | -11098.1   |      0.2   |      -554.906 |
| same_type_past_events | fomc_2025-12-10 | fomc         |        7 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.81  |         22 |  -5296.56  |      0.455 |      -240.753 |
| same_type_past_events | fomc_2026-01-28 | fomc         |        8 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.238 |         22 |  -4424.06  |      0.227 |      -201.094 |
| same_type_past_events | fomc_2026-03-18 | fomc         |        9 | {"k": 1, "c": 0.0, "H1": 10, "H2": 0}  |     0.983 |         10 |  -2675.94  |      0.1   |      -267.594 |
| same_type_past_events | fomc_2026-04-29 | fomc         |       10 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     0.824 |         24 |   4874.06  |      0.792 |       203.086 |
| same_type_past_events | fomc_2026-06-17 | fomc         |       11 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.175 |         24 |  14960.3   |      0.583 |       623.346 |
| same_type_past_events | fomc_2026-07-29 | fomc         |       12 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     2.09  |         24 | -12387.8   |      0.167 |      -516.159 |
| same_type_past_events | fomc_2026-09-16 | fomc         |       13 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     1.926 |         11 |   5220.31  |      0.727 |       474.574 |
| same_type_past_events | fomc_2026-10-28 | fomc         |       14 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     2.324 |         10 |   -482.5   |      0.3   |       -48.25  |
| same_type_past_events | midterms_2026   | election     |        1 | {"k": 3, "c": 0.5, "H1": 3, "H2": 10}  |     2.625 |         64 |  20520.6   |      0.688 |       320.635 |

## Fixed rules, no fitting (same rule on every event)

| rule                   | event_type   |   events |   trades |   net_usd |   events_positive |
|:-----------------------|:-------------|---------:|---------:|----------:|------------------:|
| fade after 5m, hold 30 | election     |        2 |       91 |  11879.4  |                 1 |
| fade after 5m, hold 30 | fomc         |       15 |      169 |  14953.4  |                 8 |
| follow 1m, hold 5      | election     |        2 |       89 |   3021.56 |                 2 |
| follow 1m, hold 5      | fomc         |       15 |      165 |  11301.9  |                 9 |
| follow 5, then fade 20 | election     |        2 |      178 |  28073.8  |                 1 |
| follow 5, then fade 20 | fomc         |       15 |      330 |  -8708.12 |                 6 |

## Which shape works where: mean net USD per event by follow minutes (rows) x fade minutes (columns)

| event_type   |   H1 |     0 |    10 |    20 |    30 |
|:-------------|-----:|------:|------:|------:|------:|
| election     |    0 |   nan |  3203 |  7623 |  3321 |
| election     |    3 |   332 |  6449 |  9973 |  3420 |
| election     |    5 |  -549 |  5402 |  7331 |  2363 |
| election     |   10 | -4095 |  -121 | -1621 | -3210 |
| fomc         |    0 |   nan |   356 |  -273 |  -260 |
| fomc         |    3 |  -290 |  -222 | -1005 |  -931 |
| fomc         |    5 |  -365 |  -388 | -1091 |  -912 |
| fomc         |   10 |  -602 | -1354 | -1340 | -1191 |

## Reaction paths after news, by event type (signed by the first 3-minute move; extra > 0 = continuation)

| instrument   |   n_news |   move_first_3m_bp |   extra_3->5m_bp |   share_continue_5m |   extra_3->15m_bp |   share_continue_15m |   extra_3->30m_bp |   share_continue_30m |   extra_3->60m_bp |   share_continue_60m | event_type   |
|:-------------|---------:|-------------------:|-----------------:|--------------------:|------------------:|---------------------:|------------------:|---------------------:|------------------:|---------------------:|:-------------|
| ES           |       15 |              7.343 |            3.456 |               0.733 |            -8.063 |                0.267 |           -11.392 |                0.333 |           -12.839 |                0.333 | election     |
| NQ           |       15 |             10.413 |            5.87  |               0.6   |           -10.552 |                0.133 |           -15.826 |                0.2   |           -11.65  |                0.333 | election     |
| RTY          |       15 |             13.424 |            3.706 |               0.667 |            -6.417 |                0.467 |            -9.853 |                0.2   |           -11.519 |                0.333 | election     |
| ZB           |       14 |              8.576 |            4.623 |               0.643 |             7.47  |                0.643 |            21.122 |                0.714 |            34.048 |                0.929 | election     |
| ZN           |       13 |              4.294 |            1.655 |               0.538 |             0.67  |                0.538 |             5.727 |                0.615 |            10.486 |                0.846 | election     |
| ZT           |       15 |              1.142 |            0.381 |               0.533 |            -0.025 |                0.667 |             1.242 |                0.533 |             2.46  |                0.6   | election     |
| ES           |       30 |             12.659 |           -1.158 |               0.467 |            -4.255 |                0.4   |            -1.485 |                0.6   |             6.066 |                0.5   | fomc         |
| NQ           |       30 |             14.366 |           -1.336 |               0.533 |            -5.074 |                0.5   |            -3.183 |                0.567 |             7.628 |                0.567 | fomc         |
| RTY          |       30 |             23.83  |            3.28  |               0.6   |             0.043 |                0.533 |             3.31  |                0.633 |             7.651 |                0.533 | fomc         |
| ZB           |       27 |              8.899 |            0.61  |               0.444 |             4.525 |                0.63  |             6.789 |                0.667 |             5.46  |                0.556 | fomc         |
| ZN           |       27 |              6.963 |            0.425 |               0.593 |             0.121 |                0.519 |             1.699 |                0.519 |             0.037 |                0.481 | fomc         |
| ZT           |       30 |              2.594 |            0.293 |               0.533 |            -0.204 |                0.5   |             0.278 |                0.567 |             0.375 |                0.5   | fomc         |

Plots: `s5_rolling_oos.png`, `s5_shape_heatmap.png`, `s5_reaction_paths_by_type.png`.