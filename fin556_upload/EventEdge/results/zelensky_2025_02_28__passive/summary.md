# Passive (limit-order) simulation: zelensky_2025_02_28

Every 5 s a 1-lot limit order joins the back of the queue at the best bid and / or ask and lives 10 s. Markout = mid h seconds after the fill minus our price (buy; reversed for sell), ticks; it includes the half spread earned. Net = 60s markout - 0.18 tick fee per side (retail IBKR, ES). Model: logistic, all book features, trained on train days. delta = 0.05.

Rules: `both` quote both sides always; `signal_side` only the side the model favours; `signal_skip` both sides unless the model leans, then only the favoured side. `*_gated` = the same rule with the liquidity risk switch: quote only when L1 depth is above the training days' 25th percentile and 60-s volatility below their 75th percentile (`calm_share` = share of seconds the switch is on).

| queue_model   | role    |     date | rule              |   orders |   fill_rate |   fills |   calm_share |   markout_1s |   markout_10s |   markout_60s |   net_60s_after_fee |   net_ticks_total |
|:--------------|:--------|---------:|:------------------|---------:|------------:|--------:|-------------:|-------------:|--------------:|--------------:|--------------------:|------------------:|
| conservative  | control | 20250205 | both              |     7160 |       0.738 |    5285 |        0.909 |       -0.16  |        -0.139 |        -0.217 |              -0.397 |          -2097.8  |
| conservative  | control | 20250205 | both_gated        |     6502 |       0.726 |    4722 |        0.909 |       -0.127 |        -0.119 |        -0.171 |              -0.351 |          -1658.46 |
| conservative  | control | 20250205 | signal_side       |     2798 |       0.623 |    1743 |        0.909 |       -0.211 |        -0.253 |        -0.198 |              -0.378 |           -658.74 |
| conservative  | control | 20250205 | signal_side_gated |     2552 |       0.603 |    1539 |        0.909 |       -0.173 |        -0.269 |        -0.272 |              -0.452 |           -696.02 |
| conservative  | control | 20250205 | signal_skip       |     4362 |       0.66  |    2879 |        0.909 |       -0.195 |        -0.209 |        -0.22  |              -0.4   |          -1152.22 |
| conservative  | event   | 20250228 | both              |     7160 |       0.849 |    6076 |        0.05  |       -0.352 |        -0.439 |        -0.49  |              -0.67  |          -4069.18 |
| conservative  | event   | 20250228 | both_gated        |      352 |       0.83  |     292 |        0.05  |       -0.277 |        -0.509 |        -0.692 |              -0.872 |           -254.56 |
| conservative  | event   | 20250228 | signal_side       |     2834 |       0.808 |    2291 |        0.05  |       -0.348 |        -0.413 |        -0.275 |              -0.455 |          -1042.88 |
| conservative  | event   | 20250228 | signal_side_gated |      141 |       0.787 |     111 |        0.05  |       -0.577 |        -0.725 |        -1.788 |              -1.968 |           -218.48 |
| conservative  | event   | 20250228 | signal_skip       |     4326 |       0.822 |    3556 |        0.05  |       -0.339 |        -0.399 |        -0.263 |              -0.443 |          -1575.08 |
| conservative  | train   | 20250220 | both              |     7160 |       0.766 |    5482 |        0.929 |       -0.146 |        -0.116 |        -0.17  |              -0.35  |          -1916.26 |
| conservative  | train   | 20250220 | both_gated        |     6658 |       0.76  |    5057 |        0.929 |       -0.134 |        -0.096 |        -0.13  |              -0.31  |          -1568.26 |
| conservative  | train   | 20250220 | signal_side       |     2754 |       0.656 |    1807 |        0.929 |       -0.177 |        -0.095 |        -0.283 |              -0.463 |           -835.76 |
| conservative  | train   | 20250220 | signal_side_gated |     2567 |       0.647 |    1662 |        0.929 |       -0.176 |        -0.111 |        -0.291 |              -0.471 |           -782.66 |
| conservative  | train   | 20250220 | signal_skip       |     4406 |       0.699 |    3081 |        0.929 |       -0.159 |        -0.118 |        -0.202 |              -0.382 |          -1178.08 |
| conservative  | train   | 20250226 | both              |     7160 |       0.838 |    5999 |        0.354 |       -0.224 |        -0.304 |        -0.377 |              -0.557 |          -3339.32 |
| conservative  | train   | 20250226 | both_gated        |     2556 |       0.821 |    2099 |        0.354 |       -0.205 |        -0.335 |        -0.384 |              -0.564 |          -1183.82 |
| conservative  | train   | 20250226 | signal_side       |     2723 |       0.793 |    2159 |        0.354 |       -0.177 |        -0.363 |        -0.777 |              -0.957 |          -2065.62 |
| conservative  | train   | 20250226 | signal_side_gated |      927 |       0.764 |     708 |        0.354 |       -0.2   |        -0.517 |        -1.468 |              -1.648 |          -1166.94 |
| conservative  | train   | 20250226 | signal_skip       |     4437 |       0.806 |    3578 |        0.354 |       -0.208 |        -0.35  |        -0.609 |              -0.789 |          -2824.54 |
| optimistic    | control | 20250205 | both              |     7160 |       0.75  |    5371 |        0.909 |       -0.141 |        -0.117 |        -0.202 |              -0.382 |          -2054.28 |
| optimistic    | control | 20250205 | both_gated        |     6502 |       0.739 |    4808 |        0.909 |       -0.106 |        -0.095 |        -0.156 |              -0.336 |          -1613.94 |
| optimistic    | control | 20250205 | signal_side       |     2798 |       0.645 |    1805 |        0.909 |       -0.173 |        -0.201 |        -0.158 |              -0.338 |           -609.4  |
| optimistic    | control | 20250205 | signal_side_gated |     2552 |       0.627 |    1601 |        0.909 |       -0.132 |        -0.21  |        -0.223 |              -0.403 |           -645.68 |
| optimistic    | control | 20250205 | signal_skip       |     4362 |       0.678 |    2959 |        0.909 |       -0.162 |        -0.17  |        -0.196 |              -0.376 |          -1113.12 |
| optimistic    | event   | 20250228 | both              |     7160 |       0.849 |    6077 |        0.05  |       -0.352 |        -0.438 |        -0.489 |              -0.669 |          -4064.86 |
| optimistic    | event   | 20250228 | both_gated        |      352 |       0.83  |     292 |        0.05  |       -0.281 |        -0.502 |        -0.683 |              -0.863 |           -252.06 |
| optimistic    | event   | 20250228 | signal_side       |     2834 |       0.809 |    2292 |        0.05  |       -0.347 |        -0.409 |        -0.272 |              -0.452 |          -1037.06 |
| optimistic    | event   | 20250228 | signal_side_gated |      141 |       0.787 |     111 |        0.05  |       -0.586 |        -0.707 |        -1.752 |              -1.932 |           -214.48 |
| optimistic    | event   | 20250228 | signal_skip       |     4326 |       0.822 |    3557 |        0.05  |       -0.339 |        -0.397 |        -0.262 |              -0.442 |          -1570.76 |
| optimistic    | train   | 20250220 | both              |     7160 |       0.779 |    5577 |        0.929 |       -0.122 |        -0.092 |        -0.134 |              -0.314 |          -1751.36 |
| optimistic    | train   | 20250220 | both_gated        |     6658 |       0.774 |    5152 |        0.929 |       -0.108 |        -0.071 |        -0.092 |              -0.272 |          -1403.36 |
| optimistic    | train   | 20250220 | signal_side       |     2754 |       0.68  |    1872 |        0.929 |       -0.122 |        -0.05  |        -0.218 |              -0.398 |           -745.46 |
| optimistic    | train   | 20250220 | signal_side_gated |     2567 |       0.673 |    1727 |        0.929 |       -0.117 |        -0.062 |        -0.221 |              -0.401 |           -692.36 |
| optimistic    | train   | 20250220 | signal_skip       |     4406 |       0.718 |    3164 |        0.929 |       -0.121 |        -0.083 |        -0.148 |              -0.328 |          -1038.02 |
| optimistic    | train   | 20250226 | both              |     7160 |       0.84  |    6011 |        0.354 |       -0.22  |        -0.3   |        -0.375 |              -0.555 |          -3335.48 |
| optimistic    | train   | 20250226 | both_gated        |     2556 |       0.823 |    2103 |        0.354 |       -0.203 |        -0.335 |        -0.373 |              -0.553 |          -1162.54 |
| optimistic    | train   | 20250226 | signal_side       |     2723 |       0.796 |    2167 |        0.354 |       -0.168 |        -0.351 |        -0.78  |              -0.96  |          -2081.06 |
| optimistic    | train   | 20250226 | signal_side_gated |      927 |       0.767 |     711 |        0.354 |       -0.194 |        -0.513 |        -1.459 |              -1.639 |          -1164.98 |
| optimistic    | train   | 20250226 | signal_skip       |     4437 |       0.808 |    3587 |        0.354 |       -0.203 |        -0.342 |        -0.607 |              -0.787 |          -2821.66 |

Value of the signal to a market maker = markout of `signal_side` minus `both`.

Every order: `passive_orders.csv.gz`. By minutes from t0: `passive_by_tau.csv`, `passive_by_tau.png`.
