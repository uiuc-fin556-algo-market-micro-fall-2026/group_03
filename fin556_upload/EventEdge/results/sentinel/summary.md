# Sentinel orders at the front of the ES queue

Trades that filled >= 3 resting orders at one price. Rank 1 = the resting order filled first (front of the FIFO queue). `share_1lot` = share of those orders that were 1 contract when added; compare with the share of 1-lots among all adds (`baseline`). Big sweeps: aggressor >= 10 contracts. Order IDs are anonymous: this is a footprint test, not proof of who did what.

## Baseline

| window              |   security_id |    adds |   share_adds_1lot |   median_add_qty |   trades |   resting_fills |
|:--------------------|--------------:|--------:|------------------:|-----------------:|---------:|----------------:|
| normal_0318_18-20   |          4916 | 1170240 |             0.861 |                1 |   103516 |          189882 |
| fomc_0319_18-20     |          4916 | 2139365 |             0.833 |                1 |   211401 |          380236 |
| normal_0327_open    |          4916 | 2015797 |             0.763 |                1 |   164056 |          333645 |
| stress_0407_open    |          4916 | 4656319 |             0.889 |                1 |   538868 |          777097 |
| zelensky_0228_16-18 |          5002 | 1599839 |             0.811 |                1 |   169108 |          354344 |

## By fill rank

| window              | rank_grp   |   fills |   share_1lot |   median_size |   median_age_s |
|:--------------------|:-----------|--------:|-------------:|--------------:|---------------:|
| fomc_0319_18-20     | 1          |   34264 |        0.704 |             1 |          0.193 |
| fomc_0319_18-20     | 2          |   34264 |        0.845 |             1 |          0.164 |
| fomc_0319_18-20     | 3-5        |   69014 |        0.819 |             1 |          0.143 |
| fomc_0319_18-20     | 6-10       |   24980 |        0.799 |             1 |          0.181 |
| fomc_0319_18-20     | 11+        |    6870 |        0.696 |             1 |          0.213 |
| normal_0318_18-20   | 1          |   16391 |        0.67  |             1 |          0.293 |
| normal_0318_18-20   | 2          |   16391 |        0.812 |             1 |          0.251 |
| normal_0318_18-20   | 3-5        |   34230 |        0.795 |             1 |          0.24  |
| normal_0318_18-20   | 6-10       |   14234 |        0.776 |             1 |          0.385 |
| normal_0318_18-20   | 11+        |    5473 |        0.712 |             1 |          0.359 |
| normal_0327_open    | 1          |   33941 |        0.729 |             1 |          0.208 |
| normal_0327_open    | 2          |   33941 |        0.876 |             1 |          0.188 |
| normal_0327_open    | 3-5        |   69030 |        0.833 |             1 |          0.185 |
| normal_0327_open    | 6-10       |   28613 |        0.809 |             1 |          0.332 |
| normal_0327_open    | 11+        |   10513 |        0.798 |             1 |          0.399 |
| stress_0407_open    | 1          |   54732 |        0.857 |             1 |          0.11  |
| stress_0407_open    | 2          |   54732 |        0.925 |             1 |          0.081 |
| stress_0407_open    | 3-5        |   88362 |        0.887 |             1 |          0.047 |
| stress_0407_open    | 6-10       |    9510 |        0.868 |             1 |          0.063 |
| stress_0407_open    | 11+        |     414 |        0.819 |             1 |          0.565 |
| zelensky_0228_16-18 | 1          |   39585 |        0.835 |             1 |          0.157 |
| zelensky_0228_16-18 | 2          |   39585 |        0.936 |             1 |          0.143 |
| zelensky_0228_16-18 | 3-5        |   81383 |        0.901 |             1 |          0.137 |
| zelensky_0228_16-18 | 6-10       |   31165 |        0.857 |             1 |          0.237 |
| zelensky_0228_16-18 | 11+        |    7033 |        0.833 |             1 |          0.338 |

## By fill rank, big sweeps only (aggressor >= 10)

| window              | rank_grp   |   fills |   share_1lot |   median_age_s |
|:--------------------|:-----------|--------:|-------------:|---------------:|
| fomc_0319_18-20     | 1          |    5843 |        0.528 |          0.554 |
| fomc_0319_18-20     | 2          |    5843 |        0.72  |          0.491 |
| fomc_0319_18-20     | 3-5        |   16560 |        0.739 |          0.388 |
| fomc_0319_18-20     | 6-10       |   18081 |        0.767 |          0.233 |
| fomc_0319_18-20     | 11+        |    6870 |        0.696 |          0.213 |
| normal_0318_18-20   | 1          |    3302 |        0.541 |          1.083 |
| normal_0318_18-20   | 2          |    3302 |        0.697 |          1.013 |
| normal_0318_18-20   | 3-5        |    9456 |        0.699 |          0.854 |
| normal_0318_18-20   | 6-10       |   10814 |        0.745 |          0.522 |
| normal_0318_18-20   | 11+        |    5473 |        0.712 |          0.359 |
| normal_0327_open    | 1          |    6293 |        0.602 |          0.774 |
| normal_0327_open    | 2          |    6293 |        0.78  |          0.711 |
| normal_0327_open    | 3-5        |   18419 |        0.774 |          0.607 |
| normal_0327_open    | 6-10       |   21796 |        0.789 |          0.446 |
| normal_0327_open    | 11+        |   10513 |        0.798 |          0.399 |
| stress_0407_open    | 1          |    2877 |        0.547 |          1.082 |
| stress_0407_open    | 2          |    2877 |        0.767 |          0.671 |
| stress_0407_open    | 3-5        |    6866 |        0.735 |          0.331 |
| stress_0407_open    | 6-10       |    3840 |        0.791 |          0.205 |
| stress_0407_open    | 11+        |     414 |        0.819 |          0.565 |
| zelensky_0228_16-18 | 1          |    5487 |        0.703 |          0.728 |
| zelensky_0228_16-18 | 2          |    5487 |        0.856 |          0.696 |
| zelensky_0228_16-18 | 3-5        |   16073 |        0.84  |          0.607 |
| zelensky_0228_16-18 | 6-10       |   19495 |        0.821 |          0.393 |
| zelensky_0228_16-18 | 11+        |    7033 |        0.833 |          0.338 |

## Replenishment: new 1-lot on the same side within a lag after a rank-1 fill

|   lag_ms | rank1_one_lot   |      n |   share_new_1lot | window              |
|---------:|:----------------|-------:|-----------------:|:--------------------|
|        1 | False           |  35196 |            0.672 | normal_0318_18-20   |
|        1 | True            |  68320 |            0.687 | normal_0318_18-20   |
|       10 | False           |  35196 |            0.848 | normal_0318_18-20   |
|       10 | True            |  68320 |            0.844 | normal_0318_18-20   |
|      100 | False           |  35196 |            0.976 | normal_0318_18-20   |
|      100 | True            |  68320 |            0.973 | normal_0318_18-20   |
|        1 | False           |  69694 |            0.698 | fomc_0319_18-20     |
|        1 | True            | 141707 |            0.71  | fomc_0319_18-20     |
|       10 | False           |  69694 |            0.88  | fomc_0319_18-20     |
|       10 | True            | 141707 |            0.878 | fomc_0319_18-20     |
|      100 | False           |  69694 |            0.992 | fomc_0319_18-20     |
|      100 | True            | 141707 |            0.991 | fomc_0319_18-20     |
|        1 | False           |  54692 |            0.62  | normal_0327_open    |
|        1 | True            | 109364 |            0.564 | normal_0327_open    |
|       10 | False           |  54692 |            0.815 | normal_0327_open    |
|       10 | True            | 109364 |            0.773 | normal_0327_open    |
|      100 | False           |  54692 |            0.982 | normal_0327_open    |
|      100 | True            | 109364 |            0.977 | normal_0327_open    |
|        1 | False           | 102977 |            0.687 | stress_0407_open    |
|        1 | True            | 435891 |            0.687 | stress_0407_open    |
|       10 | False           | 102977 |            0.906 | stress_0407_open    |
|       10 | True            | 435891 |            0.912 | stress_0407_open    |
|      100 | False           | 102977 |            0.999 | stress_0407_open    |
|      100 | True            | 435891 |            0.999 | stress_0407_open    |
|        1 | False           |  39801 |            0.7   | zelensky_0228_16-18 |
|        1 | True            | 129307 |            0.65  | zelensky_0228_16-18 |
|       10 | False           |  39801 |            0.842 | zelensky_0228_16-18 |
|       10 | True            | 129307 |            0.803 | zelensky_0228_16-18 |
|      100 | False           |  39801 |            0.979 | zelensky_0228_16-18 |
|      100 | True            | 129307 |            0.972 | zelensky_0228_16-18 |

Plot: `sentinel_rank.png`. Every resting fill: `resting_fills.parquet`.
