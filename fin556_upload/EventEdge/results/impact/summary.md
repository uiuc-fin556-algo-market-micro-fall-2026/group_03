# Event impact

News times = scheduled markers + Kalshi jumps (|3-min change| >= 0.05), inside each event regime, at least 30 minutes apart. Moves from the minute before the news; Kalshi in probability points, futures in bp (for jump-detected news, from the start of the 3-minute detection window). Final = mean move over minutes 51-60. settle = first minute after which the price stays within max(20% of the final move, 2 one-minute sigmas; 1 point for Kalshi) of it; half = first minute reaching half of the final move; given back = share of the peak move that reversed by the end; cont 5->60 = final / 5-min move. Medians across news times.

| event         | series   |   news |   abs_move_5 |   abs_final |   half_min |   settle_min |   given_back |   cont_5_60 |
|:--------------|:---------|-------:|-------------:|------------:|-----------:|-------------:|-------------:|------------:|
| election_2024 | ES       |     10 |         8.92 |       12.48 |       13.5 |         50.5 |         0.34 |        0.63 |
| election_2024 | Kalshi   |     11 |         0.5  |        3.6  |       12   |         48   |         0.32 |        3.22 |
| election_2024 | NQ       |     10 |         6.9  |       12.32 |        8   |         41   |         0.55 |        0.69 |
| election_2024 | ZN       |     10 |         4.97 |       14.08 |        8.5 |         50   |         0.42 |        1.9  |
| iran_2025     | CL       |     22 |        11.95 |       57.69 |       14.5 |         48.5 |         0.39 |        1.33 |
| iran_2025     | ES       |     22 |         6.78 |       13.56 |        9.5 |         49.5 |         0.33 |        0.8  |
| iran_2025     | Kalshi   |     31 |         6    |        5    |        0   |         47   |         0.45 |        0.66 |
| iran_2025     | NQ       |     22 |         7.96 |       12.15 |        9.5 |         49.5 |         0.4  |        0.95 |
| iran_2025     | ZN       |     22 |         2.11 |        8.31 |       14   |         47   |         0.21 |       -0.6  |
| midterms_2026 | ES       |      5 |        18    |       36.44 |        4   |         47   |         0.32 |        0.08 |
| midterms_2026 | Kalshi   |      6 |         1.97 |        5.4  |       12   |         32   |         0.12 |        1.93 |
| midterms_2026 | NQ       |      5 |        30.28 |       57.22 |       18   |         48   |         0.32 |        0.12 |
| midterms_2026 | ZN       |      5 |         2.93 |        9.66 |       16   |         45   |         0.39 |        1.48 |
| tariffs_2025  | CL       |      3 |        12.76 |      302.32 |       12   |         51   |         0.12 |        1.74 |
| tariffs_2025  | ES       |      3 |        33.08 |      220.1  |        8   |         36   |         0.12 |       -3.67 |
| tariffs_2025  | Kalshi   |      3 |         0    |        2    |       11   |         26   |         0.6  |        0.02 |
| tariffs_2025  | NQ       |      3 |        32.26 |      292.31 |        8   |         36   |         0.14 |       -3.9  |
| tariffs_2025  | ZN       |      3 |         7.06 |       34.12 |       24   |         51   |         0.24 |        7.52 |

## Who prices the news first (scheduled news only; half-time, Kalshi minus futures, minutes; > 0 = futures first)

Jump-detected news times are left out here: they are picked by a Kalshi move, so Kalshi would look first by construction.

| instrument   |   news |   median_kalshi_minus_futures_min |   share_futures_first |   share_same_minute |
|:-------------|-------:|----------------------------------:|----------------------:|--------------------:|
| CL           |      4 |                                 5 |                  0.75 |                0    |
| ES           |     19 |                                 2 |                  0.63 |                0.05 |
| NQ           |     19 |                                 2 |                  0.63 |                0.05 |
| ZN           |     19 |                                 2 |                  0.68 |                0    |

Every news time: `impact_by_news.csv`. Plot: `impact_paths.png` (median absolute path, normalised to the final move).
