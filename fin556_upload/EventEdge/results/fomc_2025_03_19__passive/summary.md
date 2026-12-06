# Passive (limit-order) simulation: fomc_2025_03_19

Every 5 s a 1-lot limit order joins the back of the queue at the best bid and / or ask and lives 10 s. Markout = mid h seconds after the fill minus our price (buy; reversed for sell), ticks; it includes the half spread earned. Net = 60s markout - 0.18 tick fee per side (retail IBKR, ES). Model: logistic, all book features, trained on train days. delta = 0.05.

Rules: `both` quote both sides always; `signal_side` only the side the model favours; `signal_skip` both sides unless the model leans, then only the favoured side. `*_gated` = the same rule with the liquidity risk switch: quote only when L1 depth is above the training days' 25th percentile and 60-s volatility below their 75th percentile (`calm_share` = share of seconds the switch is on).

| queue_model   | role    |     date | rule              |   orders |   fill_rate |   fills |   calm_share |   markout_1s |   markout_10s |   markout_60s |   net_60s_after_fee |   net_ticks_total |
|:--------------|:--------|---------:|:------------------|---------:|------------:|--------:|-------------:|-------------:|--------------:|--------------:|--------------------:|------------------:|
| conservative  | control | 20250327 | both              |     6080 |       0.801 |    4872 |        0.744 |       -0.334 |        -0.332 |        -0.312 |              -0.492 |          -2395.46 |
| conservative  | control | 20250327 | both_gated        |     4528 |       0.793 |    3589 |        0.744 |       -0.312 |        -0.344 |        -0.349 |              -0.529 |          -1897.02 |
| conservative  | control | 20250327 | signal_side       |     2102 |       0.735 |    1546 |        0.744 |       -0.432 |        -0.432 |        -0.59  |              -0.77  |          -1189.78 |
| conservative  | control | 20250327 | signal_side_gated |     1560 |       0.713 |    1112 |        0.744 |       -0.388 |        -0.389 |        -0.433 |              -0.613 |           -681.66 |
| conservative  | control | 20250327 | signal_skip       |     3978 |       0.764 |    3038 |        0.744 |       -0.382 |        -0.347 |        -0.436 |              -0.616 |          -1870.84 |
| conservative  | event   | 20250319 | both              |     5960 |       0.829 |    4938 |        0.477 |       -0.344 |        -0.335 |        -0.39  |              -0.57  |          -2813.84 |
| conservative  | event   | 20250319 | both_gated        |     2828 |       0.795 |    2249 |        0.477 |       -0.147 |        -0.113 |        -0.194 |              -0.374 |           -840.82 |
| conservative  | event   | 20250319 | signal_side       |     1945 |       0.784 |    1525 |        0.477 |       -0.376 |        -0.179 |        -0.086 |              -0.266 |           -405    |
| conservative  | event   | 20250319 | signal_side_gated |      930 |       0.725 |     674 |        0.477 |       -0.178 |        -0.099 |         0.013 |              -0.167 |           -112.32 |
| conservative  | event   | 20250319 | signal_skip       |     4015 |       0.796 |    3196 |        0.477 |       -0.351 |        -0.313 |        -0.307 |              -0.487 |          -1557.28 |
| conservative  | post    | 20250320 | both              |     5960 |       0.827 |    4930 |        0.602 |       -0.292 |        -0.247 |        -0.384 |              -0.564 |          -2782.4  |
| conservative  | post    | 20250320 | both_gated        |     3574 |       0.814 |    2910 |        0.602 |       -0.242 |        -0.253 |        -0.415 |              -0.595 |          -1731.8  |
| conservative  | post    | 20250320 | signal_side       |     2012 |       0.771 |    1551 |        0.602 |       -0.364 |        -0.37  |        -0.332 |              -0.512 |           -794.68 |
| conservative  | post    | 20250320 | signal_side_gated |     1188 |       0.756 |     898 |        0.602 |       -0.31  |        -0.455 |        -0.269 |              -0.449 |           -403.64 |
| conservative  | post    | 20250320 | signal_skip       |     3948 |       0.795 |    3140 |        0.602 |       -0.347 |        -0.255 |        -0.346 |              -0.526 |          -1651.7  |
| conservative  | train   | 20250317 | both              |     5960 |       0.815 |    4855 |        0.649 |       -0.173 |        -0.168 |        -0.126 |              -0.306 |          -1483.4  |
| conservative  | train   | 20250317 | both_gated        |     3846 |       0.806 |    3098 |        0.649 |       -0.139 |        -0.105 |        -0.108 |              -0.288 |           -893.14 |
| conservative  | train   | 20250317 | signal_side       |     1952 |       0.758 |    1480 |        0.649 |       -0.227 |        -0.225 |         0.005 |              -0.175 |           -258.4  |
| conservative  | train   | 20250317 | signal_side_gated |     1189 |       0.75  |     892 |        0.649 |       -0.206 |        -0.177 |        -0.025 |              -0.205 |           -182.56 |
| conservative  | train   | 20250317 | signal_skip       |     4008 |       0.774 |    3103 |        0.649 |       -0.206 |        -0.185 |        -0.027 |              -0.207 |           -642.04 |
| conservative  | train   | 20250318 | both              |     5960 |       0.821 |    4891 |        0.549 |       -0.25  |        -0.252 |        -0.307 |              -0.487 |          -2380.38 |
| conservative  | train   | 20250318 | both_gated        |     3262 |       0.81  |    2642 |        0.549 |       -0.214 |        -0.216 |        -0.337 |              -0.517 |          -1365.06 |
| conservative  | train   | 20250318 | signal_side       |     1922 |       0.79  |    1519 |        0.549 |       -0.308 |        -0.162 |         0.078 |              -0.102 |           -154.92 |
| conservative  | train   | 20250318 | signal_side_gated |     1028 |       0.791 |     813 |        0.549 |       -0.32  |        -0.194 |        -0.389 |              -0.569 |           -462.34 |
| conservative  | train   | 20250318 | signal_skip       |     4038 |       0.789 |    3186 |        0.549 |       -0.301 |        -0.265 |        -0.16  |              -0.34  |          -1084.48 |
| optimistic    | control | 20250327 | both              |     6080 |       0.806 |    4903 |        0.744 |       -0.31  |        -0.314 |        -0.296 |              -0.476 |          -2334.54 |
| optimistic    | control | 20250327 | both_gated        |     4528 |       0.799 |    3617 |        0.744 |       -0.286 |        -0.323 |        -0.326 |              -0.506 |          -1831.56 |
| optimistic    | control | 20250327 | signal_side       |     2102 |       0.745 |    1567 |        0.744 |       -0.371 |        -0.387 |        -0.541 |              -0.721 |          -1129.06 |
| optimistic    | control | 20250327 | signal_side_gated |     1560 |       0.725 |    1131 |        0.744 |       -0.323 |        -0.341 |        -0.371 |              -0.551 |           -623.08 |
| optimistic    | control | 20250327 | signal_skip       |     3978 |       0.771 |    3067 |        0.744 |       -0.346 |        -0.321 |        -0.41  |              -0.59  |          -1808.06 |
| optimistic    | event   | 20250319 | both              |     5960 |       0.832 |    4956 |        0.477 |       -0.332 |        -0.327 |        -0.388 |              -0.568 |          -2815.58 |
| optimistic    | event   | 20250319 | both_gated        |     2828 |       0.802 |    2267 |        0.477 |       -0.124 |        -0.099 |        -0.191 |              -0.371 |           -842.06 |
| optimistic    | event   | 20250319 | signal_side       |     1945 |       0.789 |    1535 |        0.477 |       -0.353 |        -0.167 |        -0.076 |              -0.256 |           -392.8  |
| optimistic    | event   | 20250319 | signal_side_gated |      930 |       0.735 |     684 |        0.477 |       -0.135 |        -0.079 |         0.034 |              -0.146 |           -100.12 |
| optimistic    | event   | 20250319 | signal_skip       |     4015 |       0.8   |    3212 |        0.477 |       -0.335 |        -0.303 |        -0.302 |              -0.482 |          -1547.66 |
| optimistic    | post    | 20250320 | both              |     5960 |       0.832 |    4957 |        0.602 |       -0.276 |        -0.237 |        -0.367 |              -0.547 |          -2711.76 |
| optimistic    | post    | 20250320 | both_gated        |     3574 |       0.82  |    2931 |        0.602 |       -0.218 |        -0.24  |        -0.398 |              -0.578 |          -1694.08 |
| optimistic    | post    | 20250320 | signal_side       |     2012 |       0.779 |    1567 |        0.602 |       -0.332 |        -0.34  |        -0.311 |              -0.491 |           -769.56 |
| optimistic    | post    | 20250320 | signal_side_gated |     1188 |       0.765 |     909 |        0.602 |       -0.265 |        -0.421 |        -0.26  |              -0.44  |           -399.62 |
| optimistic    | post    | 20250320 | signal_skip       |     3948 |       0.801 |    3163 |        0.602 |       -0.322 |        -0.238 |        -0.321 |              -0.501 |          -1583.34 |
| optimistic    | train   | 20250317 | both              |     5960 |       0.818 |    4875 |        0.649 |       -0.159 |        -0.166 |        -0.122 |              -0.302 |          -1473    |
| optimistic    | train   | 20250317 | both_gated        |     3846 |       0.809 |    3113 |        0.649 |       -0.123 |        -0.106 |        -0.099 |              -0.279 |           -869.34 |
| optimistic    | train   | 20250317 | signal_side       |     1952 |       0.765 |    1494 |        0.649 |       -0.202 |        -0.221 |         0.015 |              -0.165 |           -246.42 |
| optimistic    | train   | 20250317 | signal_side_gated |     1189 |       0.758 |     901 |        0.649 |       -0.176 |        -0.185 |         0.009 |              -0.171 |           -153.68 |
| optimistic    | train   | 20250317 | signal_skip       |     4008 |       0.779 |    3122 |        0.649 |       -0.185 |        -0.181 |        -0.023 |              -0.203 |           -632.96 |
| optimistic    | train   | 20250318 | both              |     5960 |       0.823 |    4907 |        0.549 |       -0.236 |        -0.24  |        -0.288 |              -0.468 |          -2295.26 |
| optimistic    | train   | 20250318 | both_gated        |     3262 |       0.814 |    2655 |        0.549 |       -0.194 |        -0.203 |        -0.309 |              -0.489 |          -1297.9  |
| optimistic    | train   | 20250318 | signal_side       |     1922 |       0.794 |    1527 |        0.549 |       -0.285 |        -0.143 |         0.102 |              -0.078 |           -119.36 |
| optimistic    | train   | 20250318 | signal_side_gated |     1028 |       0.797 |     819 |        0.549 |       -0.287 |        -0.179 |        -0.353 |              -0.533 |           -436.92 |
| optimistic    | train   | 20250318 | signal_skip       |     4038 |       0.793 |    3202 |        0.549 |       -0.278 |        -0.248 |        -0.133 |              -0.313 |          -1002.36 |

Value of the signal to a market maker = markout of `signal_side` minus `both`.

Every order: `passive_orders.csv.gz`. By minutes from t0: `passive_by_tau.csv`, `passive_by_tau.png`.
