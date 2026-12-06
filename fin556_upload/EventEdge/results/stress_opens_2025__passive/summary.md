# Passive (limit-order) simulation: stress_opens_2025

Every 5 s a 1-lot limit order joins the back of the queue at the best bid and / or ask and lives 10 s. Markout = mid h seconds after the fill minus our price (buy; reversed for sell), ticks; it includes the half spread earned. Net = 60s markout - 0.18 tick fee per side (retail IBKR, ES). Model: logistic, all book features, trained on train days. delta = 0.05.

Rules: `both` quote both sides always; `signal_side` only the side the model favours; `signal_skip` both sides unless the model leans, then only the favoured side. `*_gated` = the same rule with the liquidity risk switch: quote only when L1 depth is above the training days' 25th percentile and 60-s volatility below their 75th percentile (`calm_share` = share of seconds the switch is on).

| queue_model   | role    |     date | rule              |   orders |   fill_rate |   fills |   calm_share |   markout_1s |   markout_10s |   markout_60s |   net_60s_after_fee |   net_ticks_total |
|:--------------|:--------|---------:|:------------------|---------:|------------:|--------:|-------------:|-------------:|--------------:|--------------:|--------------------:|------------------:|
| conservative  | control | 20250205 | both              |     1400 |       0.836 |    1171 |        0.975 |       -0.286 |        -0.254 |        -0.498 |              -0.678 |           -793.78 |
| conservative  | control | 20250205 | both_gated        |     1368 |       0.837 |    1145 |        0.975 |       -0.257 |        -0.24  |        -0.486 |              -0.666 |           -763.1  |
| conservative  | control | 20250205 | signal_side       |      352 |       0.756 |     266 |        0.975 |       -0.218 |        -0.391 |         1.105 |               0.925 |            246.12 |
| conservative  | control | 20250205 | signal_side_gated |      343 |       0.758 |     260 |        0.975 |       -0.188 |        -0.335 |         0.988 |               0.808 |            210.2  |
| conservative  | control | 20250205 | signal_skip       |     1048 |       0.806 |     845 |        0.975 |       -0.289 |        -0.303 |         0.078 |              -0.102 |            -86.1  |
| conservative  | control | 20250211 | both              |     1280 |       0.824 |    1055 |        0.978 |       -0.062 |        -0.025 |         0.107 |              -0.073 |            -76.9  |
| conservative  | control | 20250211 | both_gated        |     1260 |       0.825 |    1039 |        0.978 |       -0.048 |        -0.016 |         0.126 |              -0.054 |            -56.52 |
| conservative  | control | 20250211 | signal_side       |      306 |       0.657 |     201 |        0.978 |       -0.082 |         0.144 |        -0.02  |              -0.2   |            -40.18 |
| conservative  | control | 20250211 | signal_side_gated |      298 |       0.654 |     195 |        0.978 |       -0.028 |         0.21  |         0.062 |              -0.118 |            -23.1  |
| conservative  | control | 20250211 | signal_skip       |      974 |       0.79  |     769 |        0.978 |       -0.036 |         0.106 |         0.144 |              -0.036 |            -27.42 |
| conservative  | control | 20250220 | both              |     1400 |       0.844 |    1181 |        0.994 |       -0.245 |        -0.154 |        -0.386 |              -0.566 |           -668.08 |
| conservative  | control | 20250220 | both_gated        |     1400 |       0.844 |    1181 |        0.994 |       -0.245 |        -0.154 |        -0.386 |              -0.566 |           -668.08 |
| conservative  | control | 20250220 | signal_side       |      313 |       0.748 |     234 |        0.994 |       -0.269 |         0.137 |         0.712 |               0.532 |            124.38 |
| conservative  | control | 20250220 | signal_side_gated |      313 |       0.748 |     234 |        0.994 |       -0.269 |         0.137 |         0.712 |               0.532 |            124.38 |
| conservative  | control | 20250220 | signal_skip       |     1087 |       0.822 |     893 |        0.994 |       -0.219 |        -0.078 |        -0.03  |              -0.21  |           -187.24 |
| conservative  | control | 20250226 | both              |     1400 |       0.831 |    1164 |        0.984 |       -0.334 |        -0.533 |        -0.574 |              -0.754 |           -877.52 |
| conservative  | control | 20250226 | both_gated        |     1388 |       0.833 |    1156 |        0.984 |       -0.328 |        -0.531 |        -0.566 |              -0.746 |           -862.08 |
| conservative  | control | 20250226 | signal_side       |      324 |       0.796 |     258 |        0.984 |       -0.366 |        -0.618 |        -1.107 |              -1.287 |           -331.94 |
| conservative  | control | 20250226 | signal_side_gated |      323 |       0.796 |     257 |        0.984 |       -0.377 |        -0.654 |        -1.121 |              -1.301 |           -334.26 |
| conservative  | control | 20250226 | signal_skip       |     1076 |       0.823 |     886 |        0.984 |       -0.335 |        -0.55  |        -0.77  |              -0.95  |           -841.48 |
| conservative  | event   | 20250407 | both              |     2720 |       0.818 |    2225 |        0     |       -4.136 |        -5.792 |        -7.914 |              -8.094 |         -18009.5  |
| conservative  | event   | 20250407 | signal_side       |      593 |       0.818 |     485 |        0     |       -4.558 |        -8.518 |       -13.025 |             -13.205 |          -6404.3  |
| conservative  | event   | 20250407 | signal_skip       |     2127 |       0.818 |    1739 |        0     |       -4.09  |        -6.077 |        -8.172 |              -8.352 |         -14524    |
| conservative  | event   | 20250410 | both              |     2720 |       0.85  |    2312 |        0.053 |       -1.521 |        -1.336 |        -1.135 |              -1.315 |          -3041.16 |
| conservative  | event   | 20250410 | both_gated        |      150 |       0.827 |     124 |        0.053 |       -1.097 |        -0.315 |        -0.472 |              -0.652 |            -80.82 |
| conservative  | event   | 20250410 | signal_side       |      573 |       0.857 |     491 |        0.053 |       -1.547 |        -1.818 |        -1.143 |              -1.323 |           -649.38 |
| conservative  | event   | 20250410 | signal_side_gated |       19 |       0.789 |      15 |        0.053 |       -1.433 |        -2.333 |        -8.8   |              -8.98  |           -134.7  |
| conservative  | event   | 20250410 | signal_skip       |     2147 |       0.85  |    1826 |        0.053 |       -1.618 |        -1.454 |        -1.261 |              -1.441 |          -2631.68 |
| conservative  | train   | 20250313 | both              |     1280 |       0.853 |    1092 |        0.626 |       -0.693 |        -0.746 |        -0.498 |              -0.678 |           -740.56 |
| conservative  | train   | 20250313 | both_gated        |      798 |       0.85  |     678 |        0.626 |       -0.617 |        -0.806 |        -0.709 |              -0.889 |           -602.54 |
| conservative  | train   | 20250313 | signal_side       |      325 |       0.855 |     278 |        0.626 |       -0.863 |        -0.631 |        -0.345 |              -0.525 |           -146.04 |
| conservative  | train   | 20250313 | signal_side_gated |      203 |       0.867 |     176 |        0.626 |       -0.915 |        -1.193 |        -0.594 |              -0.774 |           -136.18 |
| conservative  | train   | 20250313 | signal_skip       |      955 |       0.849 |     811 |        0.626 |       -0.827 |        -0.834 |        -0.528 |              -0.708 |           -573.98 |
| conservative  | train   | 20250327 | both              |     2720 |       0.827 |    2249 |        0.988 |       -0.387 |        -0.337 |        -0.386 |              -0.566 |          -1272.32 |
| conservative  | train   | 20250327 | both_gated        |     2692 |       0.826 |    2224 |        0.988 |       -0.384 |        -0.332 |        -0.394 |              -0.574 |          -1277.32 |
| conservative  | train   | 20250327 | signal_side       |      724 |       0.764 |     553 |        0.988 |       -0.462 |        -0.451 |        -0.247 |              -0.427 |           -236.04 |
| conservative  | train   | 20250327 | signal_side_gated |      719 |       0.762 |     548 |        0.988 |       -0.456 |        -0.447 |        -0.296 |              -0.476 |           -260.64 |
| conservative  | train   | 20250327 | signal_skip       |     1996 |       0.799 |    1595 |        0.988 |       -0.416 |        -0.442 |        -0.413 |              -0.593 |           -946.1  |
| conservative  | train   | 20250423 | both              |     1280 |       0.853 |    1092 |        0.076 |       -1.649 |        -1.44  |        -1.676 |              -1.856 |          -2026.56 |
| conservative  | train   | 20250423 | both_gated        |       94 |       0.862 |      81 |        0.076 |       -1.006 |        -0.636 |        -0.636 |              -0.816 |            -66.08 |
| conservative  | train   | 20250423 | signal_side       |      303 |       0.818 |     248 |        0.076 |       -1.512 |        -0.433 |         1.845 |               1.665 |            412.86 |
| conservative  | train   | 20250423 | signal_side_gated |       17 |       0.882 |      15 |        0.076 |       -1.133 |        -3.867 |        -4.6   |              -4.78  |            -71.7  |
| conservative  | train   | 20250423 | signal_skip       |      977 |       0.843 |     824 |        0.076 |       -1.646 |        -1.049 |        -0.801 |              -0.981 |           -808.32 |
| optimistic    | control | 20250205 | both              |     1400 |       0.838 |    1173 |        0.975 |       -0.282 |        -0.25  |        -0.502 |              -0.682 |           -800.14 |
| optimistic    | control | 20250205 | both_gated        |     1368 |       0.838 |    1147 |        0.975 |       -0.253 |        -0.236 |        -0.491 |              -0.671 |           -769.46 |
| optimistic    | control | 20250205 | signal_side       |      352 |       0.761 |     268 |        0.975 |       -0.2   |        -0.366 |         1.075 |               0.895 |            239.76 |
| optimistic    | control | 20250205 | signal_side_gated |      343 |       0.764 |     262 |        0.975 |       -0.17  |        -0.309 |         0.958 |               0.778 |            203.84 |
| optimistic    | control | 20250205 | signal_skip       |     1048 |       0.808 |     847 |        0.975 |       -0.283 |        -0.298 |         0.071 |              -0.109 |            -92.46 |
| optimistic    | control | 20250211 | both              |     1280 |       0.828 |    1060 |        0.978 |       -0.049 |        -0.019 |         0.132 |              -0.048 |            -50.8  |
| optimistic    | control | 20250211 | both_gated        |     1260 |       0.829 |    1044 |        0.978 |       -0.035 |        -0.011 |         0.151 |              -0.029 |            -30.42 |
| optimistic    | control | 20250211 | signal_side       |      306 |       0.67  |     205 |        0.978 |       -0.027 |         0.171 |         0.073 |              -0.107 |            -21.9  |
| optimistic    | control | 20250211 | signal_side_gated |      298 |       0.668 |     199 |        0.978 |        0.028 |         0.236 |         0.156 |              -0.024 |             -4.82 |
| optimistic    | control | 20250211 | signal_skip       |      974 |       0.795 |     774 |        0.978 |       -0.019 |         0.113 |         0.176 |              -0.004 |             -3.32 |
| optimistic    | control | 20250220 | both              |     1400 |       0.846 |    1184 |        0.994 |       -0.243 |        -0.155 |        -0.391 |              -0.571 |           -676.12 |
| optimistic    | control | 20250220 | both_gated        |     1400 |       0.846 |    1184 |        0.994 |       -0.243 |        -0.155 |        -0.391 |              -0.571 |           -676.12 |
| optimistic    | control | 20250220 | signal_side       |      313 |       0.751 |     235 |        0.994 |       -0.27  |         0.134 |         0.715 |               0.535 |            125.7  |
| optimistic    | control | 20250220 | signal_side_gated |      313 |       0.751 |     235 |        0.994 |       -0.27  |         0.134 |         0.715 |               0.535 |            125.7  |
| optimistic    | control | 20250220 | signal_skip       |     1087 |       0.824 |     896 |        0.994 |       -0.218 |        -0.081 |        -0.038 |              -0.218 |           -195.28 |
| optimistic    | control | 20250226 | both              |     1400 |       0.831 |    1164 |        0.984 |       -0.335 |        -0.533 |        -0.576 |              -0.756 |           -880.52 |
| optimistic    | control | 20250226 | both_gated        |     1388 |       0.833 |    1156 |        0.984 |       -0.329 |        -0.531 |        -0.568 |              -0.748 |           -865.08 |
| optimistic    | control | 20250226 | signal_side       |      324 |       0.796 |     258 |        0.984 |       -0.362 |        -0.603 |        -1.122 |              -1.302 |           -335.94 |
| optimistic    | control | 20250226 | signal_side_gated |      323 |       0.796 |     257 |        0.984 |       -0.374 |        -0.638 |        -1.136 |              -1.316 |           -338.26 |
| optimistic    | control | 20250226 | signal_skip       |     1076 |       0.823 |     886 |        0.984 |       -0.336 |        -0.55  |        -0.773 |              -0.953 |           -844.48 |
| optimistic    | event   | 20250407 | both              |     2720 |       0.818 |    2225 |        0     |       -4.136 |        -5.792 |        -7.914 |              -8.094 |         -18009.5  |
| optimistic    | event   | 20250407 | signal_side       |      593 |       0.818 |     485 |        0     |       -4.558 |        -8.518 |       -13.025 |             -13.205 |          -6404.3  |
| optimistic    | event   | 20250407 | signal_skip       |     2127 |       0.818 |    1739 |        0     |       -4.09  |        -6.077 |        -8.172 |              -8.352 |         -14524    |
| optimistic    | event   | 20250410 | both              |     2720 |       0.85  |    2312 |        0.053 |       -1.521 |        -1.336 |        -1.135 |              -1.315 |          -3041.16 |
| optimistic    | event   | 20250410 | both_gated        |      150 |       0.827 |     124 |        0.053 |       -1.097 |        -0.315 |        -0.472 |              -0.652 |            -80.82 |
| optimistic    | event   | 20250410 | signal_side       |      573 |       0.857 |     491 |        0.053 |       -1.547 |        -1.818 |        -1.143 |              -1.323 |           -649.38 |
| optimistic    | event   | 20250410 | signal_side_gated |       19 |       0.789 |      15 |        0.053 |       -1.433 |        -2.333 |        -8.8   |              -8.98  |           -134.7  |
| optimistic    | event   | 20250410 | signal_skip       |     2147 |       0.85  |    1826 |        0.053 |       -1.618 |        -1.454 |        -1.261 |              -1.441 |          -2631.68 |
| optimistic    | train   | 20250313 | both              |     1280 |       0.853 |    1092 |        0.626 |       -0.695 |        -0.745 |        -0.498 |              -0.678 |           -740.56 |
| optimistic    | train   | 20250313 | both_gated        |      798 |       0.85  |     678 |        0.626 |       -0.619 |        -0.805 |        -0.709 |              -0.889 |           -602.54 |
| optimistic    | train   | 20250313 | signal_side       |      325 |       0.855 |     278 |        0.626 |       -0.863 |        -0.631 |        -0.345 |              -0.525 |           -146.04 |
| optimistic    | train   | 20250313 | signal_side_gated |      203 |       0.867 |     176 |        0.626 |       -0.915 |        -1.193 |        -0.594 |              -0.774 |           -136.18 |
| optimistic    | train   | 20250313 | signal_skip       |      955 |       0.849 |     811 |        0.626 |       -0.829 |        -0.832 |        -0.528 |              -0.708 |           -573.98 |
| optimistic    | train   | 20250327 | both              |     2720 |       0.831 |    2261 |        0.988 |       -0.374 |        -0.315 |        -0.364 |              -0.544 |          -1230.98 |
| optimistic    | train   | 20250327 | both_gated        |     2692 |       0.831 |    2236 |        0.988 |       -0.371 |        -0.31  |        -0.373 |              -0.553 |          -1235.98 |
| optimistic    | train   | 20250327 | signal_side       |      724 |       0.772 |     559 |        0.988 |       -0.445 |        -0.414 |        -0.194 |              -0.374 |           -209.12 |
| optimistic    | train   | 20250327 | signal_side_gated |      719 |       0.771 |     554 |        0.988 |       -0.44  |        -0.41  |        -0.242 |              -0.422 |           -233.72 |
| optimistic    | train   | 20250327 | signal_skip       |     1996 |       0.804 |    1605 |        0.988 |       -0.4   |        -0.414 |        -0.39  |              -0.57  |           -915.4  |
| optimistic    | train   | 20250423 | both              |     1280 |       0.853 |    1092 |        0.076 |       -1.649 |        -1.44  |        -1.676 |              -1.856 |          -2026.56 |
| optimistic    | train   | 20250423 | both_gated        |       94 |       0.862 |      81 |        0.076 |       -1.006 |        -0.636 |        -0.636 |              -0.816 |            -66.08 |
| optimistic    | train   | 20250423 | signal_side       |      303 |       0.818 |     248 |        0.076 |       -1.512 |        -0.433 |         1.845 |               1.665 |            412.86 |
| optimistic    | train   | 20250423 | signal_side_gated |       17 |       0.882 |      15 |        0.076 |       -1.133 |        -3.867 |        -4.6   |              -4.78  |            -71.7  |
| optimistic    | train   | 20250423 | signal_skip       |      977 |       0.843 |     824 |        0.076 |       -1.646 |        -1.049 |        -0.801 |              -0.981 |           -808.32 |

Value of the signal to a market maker = markout of `signal_side` minus `both`.

Every order: `passive_orders.csv.gz`. By minutes from t0: `passive_by_tau.csv`, `passive_by_tau.png`.
