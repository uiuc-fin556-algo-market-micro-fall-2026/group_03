# S5 follow-then-fade: rolling test across events

Events (17): election_2024 (11 news), fomc_2025-01-29 (2 news), fomc_2025-03-19 (2 news), fomc_2025-05-07 (2 news), fomc_2025-06-18 (2 news), fomc_2025-07-30 (2 news), fomc_2025-09-17 (2 news), fomc_2025-10-29 (2 news), fomc_2025-12-10 (2 news), fomc_2026-01-28 (2 news), fomc_2026-03-18 (2 news), fomc_2026-04-29 (2 news), fomc_2026-06-17 (2 news), fomc_2026-07-29 (2 news), fomc_2026-09-16 (2 news), fomc_2026-10-28 (2 news), midterms_2026 (8 news)

Each event is traded with parameters chosen ONLY on the events before it. P&L per 1 contract of each of ES, NQ, RTY, ZN, ZB, ZT; costs >= 1 tick per round trip per leg + $2.5.

## Out-of-sample totals

| selection             |   events |   trades |   net_usd |   events_positive |
|:----------------------|---------:|---------:|----------:|------------------:|
| all_past_events       |       14 |      177 | -16298.9  |                 3 |
| same_type_past_events |       13 |      267 |   3250.04 |                 4 |

## Out-of-sample, event by event

| selection             | event           | event_type   |   n_past | params                                 |   calib_t |   n_trades |    net_usd |   win_rate |   avg_net_usd |
|:----------------------|:----------------|:-------------|---------:|:---------------------------------------|----------:|-----------:|-----------:|-----------:|--------------:|
| all_past_events       | fomc_2025-05-07 | fomc         |        3 | {"k": 2, "c": 1.0, "H1": 10, "H2": 0}  |     2.562 |         10 |  -2300.61  |      0.5   |      -230.061 |
| all_past_events       | fomc_2025-06-18 | fomc         |        4 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.16  |          7 |   -169.02  |      0.286 |       -24.146 |
| all_past_events       | fomc_2025-07-30 | fomc         |        5 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.042 |          9 |  -1998.11  |      0     |      -222.012 |
| all_past_events       | fomc_2025-09-17 | fomc         |        6 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     1.436 |         10 |   -895.028 |      0.5   |       -89.503 |
| all_past_events       | fomc_2025-10-29 | fomc         |        7 | {"k": 5, "c": 1.0, "H1": 10, "H2": 30} |     1.418 |         20 | -11175.9   |      0.2   |      -558.794 |
| all_past_events       | fomc_2025-12-10 | fomc         |        8 | {"k": 3, "c": 0.0, "H1": 0, "H2": 30}  |     1.809 |         12 |  -7333.28  |      0.083 |      -611.107 |
| all_past_events       | fomc_2026-01-28 | fomc         |        9 | {"k": 3, "c": 0.0, "H1": 0, "H2": 30}  |     0.98  |         10 |   -766.15  |      0.4   |       -76.615 |
| all_past_events       | fomc_2026-03-18 | fomc         |       10 | {"k": 3, "c": 0.0, "H1": 0, "H2": 10}  |     0.952 |         12 |   -539.845 |      0.25  |       -44.987 |
| all_past_events       | fomc_2026-04-29 | fomc         |       11 | {"k": 3, "c": 0.0, "H1": 0, "H2": 10}  |     0.882 |         11 |   -649.803 |      0.455 |       -59.073 |
| all_past_events       | fomc_2026-06-17 | fomc         |       12 | {"k": 1, "c": 1.0, "H1": 10, "H2": 30} |     0.977 |         12 |   6477.97  |      0.75  |       539.831 |
| all_past_events       | fomc_2026-07-29 | fomc         |       13 | {"k": 1, "c": 0.0, "H1": 3, "H2": 0}   |     1.731 |         11 |  -2734.32  |      0     |      -248.574 |
| all_past_events       | fomc_2026-09-16 | fomc         |       14 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     1.886 |         11 |   5177.07  |      0.727 |       470.643 |
| all_past_events       | fomc_2026-10-28 | fomc         |       15 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     2.268 |         10 |   -522.84  |      0.3   |       -52.284 |
| all_past_events       | midterms_2026   | election     |       16 | {"k": 3, "c": 0.5, "H1": 0, "H2": 10}  |     2.357 |         32 |   1130.97  |      0.469 |        35.343 |
| same_type_past_events | fomc_2025-06-18 | fomc         |        3 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     3.175 |          7 |   -169.02  |      0.286 |       -24.146 |
| same_type_past_events | fomc_2025-07-30 | fomc         |        4 | {"k": 5, "c": 1.0, "H1": 10, "H2": 0}  |     2.877 |          9 |  -1998.11  |      0     |      -222.012 |
| same_type_past_events | fomc_2025-09-17 | fomc         |        5 | {"k": 5, "c": 1.0, "H1": 10, "H2": 10} |     2.358 |         20 |  -2888.18  |      0.5   |      -144.409 |
| same_type_past_events | fomc_2025-10-29 | fomc         |        6 | {"k": 5, "c": 1.0, "H1": 10, "H2": 30} |     2.248 |         20 | -11175.9   |      0.2   |      -558.794 |
| same_type_past_events | fomc_2025-12-10 | fomc         |        7 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.758 |         22 |  -5383.92  |      0.455 |      -244.724 |
| same_type_past_events | fomc_2026-01-28 | fomc         |        8 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.184 |         22 |  -4511.42  |      0.227 |      -205.065 |
| same_type_past_events | fomc_2026-03-18 | fomc         |        9 | {"k": 1, "c": 0.0, "H1": 10, "H2": 0}  |     0.929 |         10 |  -2715.84  |      0.1   |      -271.584 |
| same_type_past_events | fomc_2026-04-29 | fomc         |       10 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     0.759 |         24 |   4780.62  |      0.792 |       199.193 |
| same_type_past_events | fomc_2026-06-17 | fomc         |       11 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     1.104 |         24 |  14866.9   |      0.583 |       619.453 |
| same_type_past_events | fomc_2026-07-29 | fomc         |       12 | {"k": 2, "c": 0.0, "H1": 10, "H2": 30} |     2.019 |         24 | -12481.3   |      0.167 |      -520.052 |
| same_type_past_events | fomc_2026-09-16 | fomc         |       13 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     1.876 |         11 |   5177.07  |      0.727 |       470.643 |
| same_type_past_events | fomc_2026-10-28 | fomc         |       14 | {"k": 5, "c": 0.0, "H1": 0, "H2": 10}  |     2.272 |         10 |   -522.84  |      0.3   |       -52.284 |
| same_type_past_events | midterms_2026   | election     |        1 | {"k": 3, "c": 0.5, "H1": 3, "H2": 10}  |     2.477 |         64 |  20271.9   |      0.688 |       316.749 |

## Fixed rules, no fitting (same rule on every event)

| rule                   | event_type   |   events |   trades |   net_usd |   events_positive |
|:-----------------------|:-------------|---------:|---------:|----------:|------------------:|
| fade after 5m, hold 30 | election     |        2 |       91 |  11521.9  |                 1 |
| fade after 5m, hold 30 | fomc         |       15 |      169 |  14289    |                 8 |
| follow 1m, hold 5      | election     |        2 |       89 |   2667.94 |                 1 |
| follow 1m, hold 5      | fomc         |       15 |      165 |  10651.7  |                 9 |
| follow 5, then fade 20 | election     |        2 |      178 |  27366.5  |                 1 |
| follow 5, then fade 20 | fomc         |       15 |      330 | -10008.5  |                 6 |

## Which shape works where: mean net USD per event by follow minutes (rows) x fade minutes (columns)

| event_type   |   H1 |     0 |    10 |    20 |    30 |
|:-------------|-----:|------:|------:|------:|------:|
| election     |    0 |   nan |  3070 |  7490 |  3197 |
| election     |    3 |   199 |  6183 |  9707 |  3173 |
| election     |    5 |  -682 |  5136 |  7071 |  2116 |
| election     |   10 | -4228 |  -387 | -1868 | -3457 |
| fomc         |    0 |   nan |   317 |  -312 |  -299 |
| fomc         |    3 |  -329 |  -300 | -1082 | -1008 |
| fomc         |    5 |  -403 |  -465 | -1169 |  -990 |
| fomc         |   10 |  -640 | -1431 | -1418 | -1268 |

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