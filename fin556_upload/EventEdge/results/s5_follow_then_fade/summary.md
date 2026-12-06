# S5 follow-then-fade: rolling test across events

Events (17): election_2024 (11 news), fomc_2025-01-29 (2 news), fomc_2025-03-19 (2 news), fomc_2025-05-07 (2 news), fomc_2025-06-18 (2 news), fomc_2025-07-30 (2 news), fomc_2025-09-17 (2 news), fomc_2025-10-29 (2 news), fomc_2025-12-10 (2 news), fomc_2026-01-28 (2 news), fomc_2026-03-18 (2 news), fomc_2026-04-29 (2 news), fomc_2026-06-17 (2 news), fomc_2026-07-29 (2 news), fomc_2026-09-16 (2 news), fomc_2026-10-28 (2 news), midterms_2026 (8 news)

Each event is traded with parameters chosen ONLY on the events before it. P&L per 1 contract of each of ES, NQ, RTY, ZN, ZB, ZT; costs >= 1 tick per round trip per leg + $2.5.

## Out-of-sample totals

| selection             |   events |   trades |   net_usd |   events_positive |
|:----------------------|---------:|---------:|----------:|------------------:|
| all_past_events       |       14 |      174 | -15247.8  |                 3 |
| same_type_past_events |       13 |      267 |   3634.06 |                 4 |

## Out-of-sample, event by event

| selection             | event           | event_type   |   n_past | params                                 |   calib_t |   n_trades |    net_usd |   win_rate |   avg_net_usd |
|:----------------------|:----------------|:-------------|---------:|:---------------------------------------|----------:|-----------:|-----------:|-----------:|--------------:|
| all_past_events       | fomc_2025-05-07 | fomc         |        3 | {"k": 1, "c": 0.5, "H1": 3, "H2": 0}   |     2.616 |          7 |  -1490.62  |      0.143 |      -212.946 |
| all_past_events       | fomc_2025-06-18 | fomc         |        4 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.179 |          7 |   -157.5   |      0.286 |       -22.5   |
| all_past_events       | fomc_2025-07-30 | fomc         |        5 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.064 |          9 |  -1983.75  |      0     |      -220.417 |
| all_past_events       | fomc_2025-09-17 | fomc         |        6 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     1.461 |         10 |   -879.688 |      0.5   |       -87.969 |
| all_past_events       | fomc_2025-10-29 | fomc         |        7 | {"k": 5, "c": 1.0, "H1": 10, "H2": 30} |     1.44  |         20 | -11148.1   |      0.2   |      -557.406 |
| all_past_events       | fomc_2025-12-10 | fomc         |        8 | {"k": 3, "c": 0.0, "H1": 0, "H2": 30}  |     1.829 |         12 |  -7316.56  |      0.083 |      -609.714 |
| all_past_events       | fomc_2026-01-28 | fomc         |        9 | {"k": 3, "c": 0.0, "H1": 0, "H2": 30}  |     1.002 |         10 |   -751.25  |      0.4   |       -75.125 |
| all_past_events       | fomc_2026-03-18 | fomc         |       10 | {"k": 3, "c": 0.0, "H1": 0, "H2": 10}  |     0.98  |         12 |   -523.125 |      0.25  |       -43.594 |
| all_past_events       | fomc_2026-04-29 | fomc         |       11 | {"k": 3, "c": 0.0, "H1": 0, "H2": 10}  |     0.913 |         11 |   -634.063 |      0.455 |       -57.642 |
| all_past_events       | fomc_2026-06-17 | fomc         |       12 | {"k": 1, "c": 1.0, "H1": 10, "H2": 30} |     1.001 |         12 |   6494.69  |      0.75  |       541.224 |
| all_past_events       | fomc_2026-07-29 | fomc         |       13 | {"k": 1, "c": 0.0, "H1": 3, "H2": 0}   |     1.781 |         11 |  -2718.44  |      0     |      -247.131 |
| all_past_events       | fomc_2026-09-16 | fomc         |       14 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     1.91  |         11 |   5192.81  |      0.727 |       472.074 |
| all_past_events       | fomc_2026-10-28 | fomc         |       15 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     2.293 |         10 |   -507.5   |      0.3   |       -50.75  |
| all_past_events       | midterms_2026   | election     |       16 | {"k": 3, "c": 0.5, "H1": 0, "H2": 10}  |     2.386 |         32 |   1175.31  |      0.469 |        36.729 |
| same_type_past_events | fomc_2025-06-18 | fomc         |        3 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     3.185 |          7 |   -157.5   |      0.286 |       -22.5   |
| same_type_past_events | fomc_2025-07-30 | fomc         |        4 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.891 |          9 |  -1983.75  |      0     |      -220.417 |
| same_type_past_events | fomc_2025-09-17 | fomc         |        5 | {"k": 5, "c": 1.0, "H1": 10, "H2": 10} |     2.385 |         20 |  -2857.5   |      0.5   |      -142.875 |
| same_type_past_events | fomc_2025-10-29 | fomc         |        6 | {"k": 5, "c": 1.0, "H1": 10, "H2": 30} |     2.264 |         20 | -11148.1   |      0.2   |      -557.406 |
| same_type_past_events | fomc_2025-12-10 | fomc         |        7 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.777 |         22 |  -5351.56  |      0.455 |      -243.253 |
| same_type_past_events | fomc_2026-01-28 | fomc         |        8 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.203 |         22 |  -4479.06  |      0.227 |      -203.594 |
| same_type_past_events | fomc_2026-03-18 | fomc         |        9 | {"k": 1, "c": 0.0, "H1": 10, "H2": 0}  |     0.948 |         10 |  -2700.94  |      0.1   |      -270.094 |
| same_type_past_events | fomc_2026-04-29 | fomc         |       10 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     0.783 |         24 |   4814.06  |      0.792 |       200.586 |
| same_type_past_events | fomc_2026-06-17 | fomc         |       11 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.13  |         24 |  14900.3   |      0.583 |       620.846 |
| same_type_past_events | fomc_2026-07-29 | fomc         |       12 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     2.045 |         24 | -12447.8   |      0.167 |      -518.659 |
| same_type_past_events | fomc_2026-09-16 | fomc         |       13 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     1.894 |         11 |   5192.81  |      0.727 |       472.074 |
| same_type_past_events | fomc_2026-10-28 | fomc         |       14 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     2.291 |         10 |   -507.5   |      0.3   |       -50.75  |
| same_type_past_events | midterms_2026   | election     |        1 | {"k": 3, "c": 0.5, "H1": 3, "H2": 10}  |     2.529 |         64 |  20360.6   |      0.688 |       318.135 |

## Fixed rules, no fitting (same rule on every event)

| rule                   | event_type   |   events |   trades |   net_usd |   events_positive |
|:-----------------------|:-------------|---------:|---------:|----------:|------------------:|
| fade after 5m, hold 30 | election     |        2 |       91 |  11651.9  |                 1 |
| fade after 5m, hold 30 | fomc         |       15 |      169 |  14530.9  |                 8 |
| follow 1m, hold 5      | election     |        2 |       89 |   2799.06 |                 1 |
| follow 1m, hold 5      | fomc         |       15 |      165 |  10889.4  |                 9 |
| follow 5, then fade 20 | election     |        2 |      178 |  27628.8  |                 1 |
| follow 5, then fade 20 | fomc         |       15 |      330 |  -9533.12 |                 6 |

## Which shape works where: mean net USD per event by follow minutes (rows) x fade minutes (columns)

| event_type   |   H1 |     0 |    10 |    20 |    30 |
|:-------------|-----:|------:|------:|------:|------:|
| election     |    0 |   nan |  3117 |  7537 |  3241 |
| election     |    3 |   246 |  6278 |  9802 |  3261 |
| election     |    5 |  -634 |  5231 |  7164 |  2204 |
| election     |   10 | -4181 |  -292 | -1780 | -3369 |
| fomc         |    0 |   nan |   331 |  -298 |  -285 |
| fomc         |    3 |  -315 |  -271 | -1054 |  -980 |
| fomc         |    5 |  -389 |  -437 | -1141 |  -961 |
| fomc         |   10 |  -626 | -1403 | -1389 | -1240 |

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